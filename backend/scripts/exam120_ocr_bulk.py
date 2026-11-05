# -*- coding: utf-8 -*-
"""集成考卷_衢宁120 的全量 OCR 吞吐实测（1015 页 / 120 件 / 102 卷）。

用 ``split_merge`` + ``output_format=searchable`` 跑整卷：OCR 在服务端是单锁串行，
所以这条用例的耗时就是「一次真实的全量双层 PDF 作业」的耗时。

用法（服务需先启动，默认 8016）：
    cd backend
    .venv\\Scripts\\python.exe scripts\\exam120_ocr_bulk.py
"""
from __future__ import annotations

import json
import os
import statistics
import threading
import time
from pathlib import Path

import psutil
import pymupdf as fitz
import requests

BASE = (os.environ.get("OV_BASE") or "http://127.0.0.1:8016").rstrip("/")
BACKEND = Path(__file__).resolve().parent.parent
STAGE = BACKEND / "data" / "exam120"
OUT = STAGE / "out" / "F3_ocr_all"


def main() -> int:
    stage = json.loads((STAGE / "stage.json").read_text(encoding="utf-8"))
    rows = json.loads((STAGE / "tables" / "volume_rows.json").read_text(encoding="utf-8"))
    folder = stage["tree"]["folder"]
    if OUT.exists():
        import shutil
        shutil.rmtree(OUT, ignore_errors=True)
    pid = next((c.pid for c in psutil.net_connections(kind="inet")
                if c.status == psutil.CONN_LISTEN and c.laddr and c.laddr.port == 8016), None)
    proc = psutil.Process(pid) if pid else None

    peak = {"rss": 0}
    stop = threading.Event()

    def sample() -> None:
        while not stop.is_set():
            try:
                if proc:
                    peak["rss"] = max(peak["rss"], proc.memory_info().rss)
            except Exception:
                pass
            stop.wait(0.5)

    th = threading.Thread(target=sample, daemon=True)
    th.start()

    options = {
        "dpi": 120, "jpeg_quality": 80, "output_format": "searchable",
        "rows": rows, "layout": "by_volume", "export_catalog": True,
        "output_dir": str(OUT),
    }
    t0 = time.time()
    r = requests.post(f"{BASE}/api/tasks",
                      data={"target": "split_merge", "source_folder": folder,
                            "recursive": "true",
                            "options": json.dumps(options, ensure_ascii=False)}, timeout=300)
    if r.status_code != 200:
        print(f"建任务失败 {r.status_code}: {r.text[:300]}")
        return 1
    tid = r.json()["task_id"]
    print(f"全量 OCR 任务 {tid} 已提交：{len(rows)} 件 / {sum(int(x['pages']) for x in [{}]) if False else ''}"
          f"{stage['tree']['total_pages']} 页 → {OUT}")

    last = 0
    while True:
        s = requests.get(f"{BASE}/api/tasks/{tid}", timeout=60).json()
        if s["status"] in ("done", "error", "cancelled"):
            break
        done = s["pages_done"]
        if done and done // 100 != last:
            last = done // 100
            el = time.time() - t0
            print(f"  进度 {done}/{s['pages_total']} 页  {el:.0f}s  {done / el:.2f} 页/秒")
        time.sleep(2)
    el = time.time() - t0
    stop.set()

    total = sum(f["pages"] for f in s["files"])
    done_pages = sum(f["pages_done"] for f in s["files"])
    pdfs = [p for p in OUT.rglob("*.pdf") if p.is_file()]
    size_mb = sum(p.stat().st_size for p in pdfs) / (1 << 20)
    text_chars = 0
    zero_text = []
    for p in pdfs:
        d = fitz.open(str(p))
        try:
            n = sum(len(page.get_text().strip()) for page in d)
        finally:
            d.close()
        text_chars += n
        if n == 0:
            zero_text.append(p.name)
    ocr_ms = [f["stage_ms"].get("ocr", 0) for f in s["files"] if f["stage_ms"].get("ocr")]
    res = {
        "task": tid, "status": s["status"], "items": len(s["files"]),
        "pages": total, "pages_done": done_pages,
        "elapsed_s": round(el, 1),
        "pages_per_s": round(done_pages / el, 3),
        "s_per_page": round(el / max(done_pages, 1), 3),
        "peak_rss_gb": round(peak["rss"] / (1 << 30), 2),
        "pdf_count": len(pdfs), "pdf_total_mb": round(size_mb, 1),
        "text_chars": text_chars, "chars_per_page": round(text_chars / max(done_pages, 1), 1),
        "zero_text_files": zero_text[:10], "zero_text_count": len(zero_text),
        "per_item_ocr_s": {"max": round(max(ocr_ms) / 1000, 1) if ocr_ms else 0,
                           "median": round(statistics.median(ocr_ms) / 1000, 1) if ocr_ms else 0},
        "archive": s.get("archive"),
    }
    (STAGE / "results").mkdir(parents=True, exist_ok=True)
    (STAGE / "results" / "F3_ocr_all.json").write_text(
        json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0 if s["status"] == "done" else 1


if __name__ == "__main__":
    raise SystemExit(main())
