"""分件合并端到端自测：40 页扫描流 + 客户分件表 → 12 件 / 3 卷 / 卷内目录。

用法（服务需已在 8000 端口运行，可用 OV_BASE 覆盖）：
    cd backend
    .venv\\Scripts\\python.exe scripts\\e2e_split.py

覆盖：
1. 40 页样张生成（每页有唯一页码标记，便于验证切片是否错位）
2. /api/scan 扫描源目录，统计页流页数
3. /api/sheet/validate 卷内页码模式（volume）判定与 g_start/g_end 换算
4. /api/tasks split_merge 全流程（source_folder 提交）：逐件双层 PDF / 按案卷归档 / 卷合并书签 / 卷内目录 xlsx
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

import pymupdf as fitz
import requests
from PIL import Image, ImageDraw, ImageFont

BASE = (os.environ.get("OV_BASE") or "http://127.0.0.1:8000").rstrip("/")
ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "data" / "samples" / "archive"
TOTAL_PAGES = 40
DPI = 150
W, H = int(8.27 * DPI), int(11.69 * DPI)

# 客户模板（模板.xlsx）12 行原样，页号为**卷内页码**
ROWS = [
    ("001-002-0001", "001-002-0001-001", "1", "题名1", "文件1"),
    ("001-002-0001", "001-002-0001-002", "4-10", "题名2", "文件2"),
    ("001-002-0002", "001-002-0002-001", "1", "题名3", "文件3"),
    ("001-002-0002", "001-002-0002-002", "3", "题名4", "文件4"),
    ("001-002-0002", "001-002-0002-003", "5", "题名5", "文件5"),
    ("001-002-0002", "001-002-0002-004", "10", "题名6", "文件6"),
    ("001-002-0002", "001-002-0002-005", "12", "题名7", "文件7"),
    ("001-002-0002", "001-002-0002-006", "14", "题名8", "文件8"),
    ("001-002-0003", "001-002-0003-001", "1", "题名9", "文件9"),
    ("001-002-0003", "001-002-0003-002", "4", "题名10", "文件10"),
    ("001-002-0003", "001-002-0003-003", "5", "题名11", "文件11"),
    ("001-002-0003", "001-002-0003-004", "7-15", "题名12", "文件12"),
]

FONT_CANDIDATES = [r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simhei.ttf"]


def font(size: int):
    for p in FONT_CANDIDATES:
        if Path(p).exists():
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    return ImageFont.load_default()


def make_pages() -> list[Path]:
    SAMPLES.mkdir(parents=True, exist_ok=True)
    paths = []
    for i in range(1, TOTAL_PAGES + 1):
        p = SAMPLES / f"scan_{i:03d}.png"
        paths.append(p)
        if p.exists():
            continue
        img = Image.new("RGB", (W, H), "white")
        d = ImageDraw.Draw(img)
        d.text((90, 80), f"PAGE {i:03d}", font=font(56), fill="black")
        d.text((90, 190), f"第 {i} 页 档案数字化加工测试", font=font(34), fill=(20, 20, 20))
        d.text((90, 260), "本页用于验证分件合并的页序切片是否正确。", font=font(26), fill=(40, 40, 40))
        d.text((90, 320), f"全宗号 001 目录号 002 页码 {i}", font=font(26), fill=(40, 40, 40))
        d.rectangle([90, 420, W - 90, 424], fill="black")
        img.save(p, dpi=(DPI, DPI))
    return paths


def sheet_rows() -> list[dict]:
    return [
        {"idx": i, "volume_no": v, "file_no": f, "page_spec": s, "title": t, "extra": e}
        for i, (v, f, s, t, e) in enumerate(ROWS)
    ]


def wait_task(tid: str, timeout: float = 1800.0) -> dict:
    t0 = time.time()
    last = 0
    while time.time() - t0 < timeout:
        r = requests.get(f"{BASE}/api/tasks/{tid}", timeout=15).json()
        done = sum(f["pages_done"] for f in r["files"])
        if done != last:
            last = done
            print(f"  进度 {done}/{r['pages_total']} 页 · {r['status']}")
        if r["status"] in ("done", "error", "cancelled"):
            return r
        time.sleep(0.5)
    raise TimeoutError(tid)


def norm(s: str) -> str:
    return re.sub(r"\s+", "", s)


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:
        pass
    fails: list[str] = []

    def check(cond: bool, msg: str) -> None:
        print(("  PASS  " if cond else "  FAIL  ") + msg)
        if not cond:
            fails.append(msg)

    print("== 1. 生成 40 页样张 ==")
    pages = make_pages()
    print(f"   {len(pages)} 页 → {SAMPLES}")

    print("== 2. 扫描源目录 /api/scan ==")
    r = requests.post(f"{BASE}/api/scan", json={"folder": str(SAMPLES)}, timeout=300)
    r.raise_for_status()
    scan = r.json()
    print(f"   folder={scan['folder']} total_pages={scan['total_pages']}")
    check(scan["total_pages"] == TOTAL_PAGES, f"页流总页数 = {TOTAL_PAGES}")
    check(len(scan["files"]) == TOTAL_PAGES, "逐文件页数逐条返回")

    print("== 3. 分件表校验 /api/sheet/validate（卷内页码模式）==")
    r = requests.post(
        f"{BASE}/api/sheet/validate",
        json={"rows": sheet_rows(), "total_pages": TOTAL_PAGES},
        timeout=60,
    )
    r.raise_for_status()
    val = r.json()
    print(json.dumps({k: v for k, v in val.items() if k != "rows"}, ensure_ascii=False))
    check(val.get("mode") == "volume", "自动判定为 volume（卷内页码）模式")
    check(val["covered_pages"] == TOTAL_PAGES, f"覆盖页数 = {TOTAL_PAGES}")
    check(val["uncovered"] == [], "无空洞")
    check(val["overlaps"] == [], "无重叠")
    check(val["ok"] is True, "校验整体通过")

    by_no = {row["file_no"]: row for row in val["rows"]}
    exp = {
        "001-002-0001-001": (1, 3, 1, 3),
        "001-002-0001-002": (4, 10, 4, 10),
        "001-002-0002-001": (1, 2, 11, 12),
        "001-002-0002-006": (14, 15, 24, 25),
        "001-002-0003-001": (1, 3, 26, 28),
        "001-002-0003-004": (7, 15, 32, 40),
    }
    for no, (s, e, gs, ge) in exp.items():
        row = by_no.get(no, {})
        check(
            (row.get("start"), row.get("end"), row.get("g_start"), row.get("g_end"))
            == (s, e, gs, ge),
            f"{no} 卷内 {s}-{e} / 全局 {gs}-{ge}（实际 {row.get('start')}-{row.get('end')}"
            f" / {row.get('g_start')}-{row.get('g_end')}）",
        )

    print("== 4. 提交分件合并任务 ==")
    options = {
        "rows": val["rows"],
        "dpi": DPI,
        "jpeg_quality": 80,
        "layout": "by_volume",
        "merge_volume": True,
        "name_pattern": "{file_no}_{title}",
        "export_catalog": True,
    }
    r = requests.post(
        f"{BASE}/api/tasks",
        data={"source_folder": str(SAMPLES), "target": "split_merge",
              "options": json.dumps(options, ensure_ascii=False)},
        timeout=120,
    )
    r.raise_for_status()
    tid = r.json()["task_id"]
    print(f"   task={tid}")
    task = wait_task(tid)
    check(task["status"] == "done", f"任务状态 done（实际 {task['status']} {task.get('error') or ''}）")
    stat = task.get("archive") or {}
    print(f"   archive={stat}")
    check(stat.get("items") == 12, "产出 12 件")
    check(stat.get("volumes") == 3, "归入 3 个案卷")
    check(stat.get("pages") == TOTAL_PAGES, f"总页数 {TOTAL_PAGES}")

    out = Path(task["out_dir"])
    print(f"== 5. 校验输出 {out} ==")
    for vol in ("001-002-0001", "001-002-0002", "001-002-0003"):
        check((out / vol).is_dir(), f"案卷目录 {vol}")

    pdfs = sorted(out.glob("*/*.pdf"))
    item_pdfs = [p for p in pdfs if not p.stem.endswith("_案卷")]
    check(len(item_pdfs) == 12, f"12 件 PDF（实际 {len(item_pdfs)}）")

    # 页数逐件核对 + 首页文本层核对（验证切片没有错位）
    def pages_of(p: Path) -> int:
        d = fitz.open(str(p))
        try:
            return d.page_count
        finally:
            d.close()

    def first_text(p: Path) -> str:
        d = fitz.open(str(p))
        try:
            return norm(d[0].get_text())
        finally:
            d.close()

    expect_pages = {
        "001-002-0001-001_题名1.pdf": (3, 1),
        "001-002-0001-002_题名2.pdf": (7, 4),
        "001-002-0002-004_题名6.pdf": (2, 20),
        "001-002-0003-004_题名12.pdf": (9, 32),
    }
    for name, (n, first_global_page) in expect_pages.items():
        hit = [p for p in item_pdfs if p.name == name]
        check(bool(hit), f"存在 {name}")
        if not hit:
            continue
        p = hit[0]
        check(pages_of(p) == n, f"{name} 页数 {n}（实际 {pages_of(p)}）")
        txt = first_text(p)
        marker = f"PAGE{first_global_page:03d}"
        check(marker in txt, f"{name} 首页文本层含 {marker}（实际前 40 字：{txt[:40]}）")

    # 卷合并 + 书签
    vol1_pdf = out / "001-002-0001" / "001-002-0001_案卷.pdf"
    check(vol1_pdf.exists(), "卷合并产出 001-002-0001_案卷.pdf")
    if vol1_pdf.exists():
        d = fitz.open(str(vol1_pdf))
        try:
            check(d.page_count == 10, f"卷合并页数 10（实际 {d.page_count}）")
            toc = d.get_toc()
            check(len(toc) == 2, f"卷合并书签 2 条（实际 {len(toc)}）")
        finally:
            d.close()

    # 目录 xlsx
    cat = out / "_卷内目录.xlsx"
    check(cat.exists(), "产出 _卷内目录.xlsx")
    if cat.exists():
        from openpyxl import load_workbook

        wb = load_workbook(cat)
        ws = wb.active
        check(ws.max_row - 1 == 12, f"卷内目录 12 行（实际 {ws.max_row - 1}）")
        wb.close()

    print()
    if fails:
        print(f"FAILED {len(fails)} 项：")
        for f in fails:
            print("  -", f)
        return 1
    print("ALL PASS ✔")
    return 0


if __name__ == "__main__":
    sys.exit(main())
