"""端到端自测：样张落盘 → source_folder 建任务 → 轮询 → 验证双层 PDF 文本层 → 打印指标。"""
import json
import os
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

import pymupdf as fitz
import requests

BASE = (os.environ.get("OV_BASE") or "http://127.0.0.1:8000").rstrip("/")
SAMPLES = Path(__file__).resolve().parent.parent / "data" / "samples"
STAGED: list[str] = []  # 本次运行落盘的临时源目录，结束时统一清理


def stage(*items: tuple[str, Path]) -> str:
    """把样张复制进独立临时目录，返回目录路径（任务只读这个目录）。

    每个任务一个目录：批内文件集合不同，混在一个目录会互相串页。
    """
    d = Path(tempfile.mkdtemp(prefix="e2e_src_"))
    STAGED.append(str(d))
    for name, src in items:
        shutil.copy(src, d / name)
    return str(d)


def submit(target: str, options: dict, folder: str) -> str:
    r = requests.post(
        f"{BASE}/api/tasks",
        data={"target": target, "options": json.dumps(options),
              "source_folder": folder},
        timeout=120,
    )
    r.raise_for_status()
    return r.json()["task_id"]


def wait_task(tid: str, timeout: float = 600.0) -> dict:
    t0 = time.time()
    while time.time() - t0 < timeout:
        r = requests.get(f"{BASE}/api/tasks/{tid}", timeout=10).json()
        if r["status"] in ("done", "error", "cancelled"):
            return r
        time.sleep(0.5)
    raise TimeoutError(tid)


def main() -> int:
    print("== system ==", requests.get(f"{BASE}/api/system", timeout=10).json())

    # 1) 图像 → 双层 PDF
    tid = submit("image2pdf", {"dpi": 200},
                 stage(("sample1.png", SAMPLES / "sample1.png"),
                       ("sample2.png", SAMPLES / "sample2.png")))
    print("image2pdf task:", tid)
    task = wait_task(tid)
    print(json.dumps(task, ensure_ascii=False, indent=2))

    pdf_path = None
    data_root = Path(task["out_dir"]) if task.get("out_dir") else (
        Path(__file__).resolve().parent.parent / "data" / tid / "out"
    )
    for f in task["files"]:
        for name in f["outputs"]:
            if name.endswith(".pdf"):
                pdf_path = data_root / name
    assert pdf_path and pdf_path.exists(), "未找到输出 PDF"

    doc = fitz.open(str(pdf_path))
    raw = doc[0].get_text()
    text = re.sub(r"\s+", "", raw)  # 词级写入会引入换行，去空白后比对内容
    print("== 文本层抽取（前 120 字）==")
    print(text[:120])
    ok = ("双层" in text) or ("转换" in text)
    print("文本层校验:", "PASS" if ok else "FAIL", "| 页数:", doc.page_count)
    doc.close()

    # 2) 双页 TIFF → PNG
    t2 = wait_task(submit("tiff2png", {},
                          stage(("sample_multi.tiff", SAMPLES / "sample_multi.tiff"))))
    print("tiff2png:", t2["status"], [o for f in t2["files"] for o in f["outputs"]])

    # 2b) JPG 输入 → 双层 PDF（验证 JPEG 格式支持）
    t_jpg = wait_task(submit("image2pdf", {"dpi": 200},
                             stage(("sample1.jpg", SAMPLES / "sample1.jpg"))))
    print("jpg2pdf:", t_jpg["status"], [o for f in t_jpg["files"] for o in f["outputs"]])

    # 2c) 批量：一次提交 3 个文件（png×2 + jpg×1）
    t_batch = wait_task(submit(
        "image2pdf", {"dpi": 200},
        stage(("sample1.png", SAMPLES / "sample1.png"),
              ("sample2.png", SAMPLES / "sample2.png"),
              ("sample1.jpg", SAMPLES / "sample1.jpg"))))
    done_files = sum(1 for f in t_batch["files"] if f["status"] == "done")
    print(f"batch image2pdf: {t_batch['status']}, {done_files}/{len(t_batch['files'])} files done")
    all_zip_ok = requests.get(
        f"{BASE}/api/results/{t_batch['id']}/all/all.zip", timeout=60
    ).status_code == 200
    print("zip-all download:", "PASS" if all_zip_ok else "FAIL")

    # 2c-3) 多页 G4 TIFF → 多页可搜索 PDF
    t_tp = wait_task(submit("image2pdf", {"dpi": 200},
                            stage(("sample_multi.tiff", SAMPLES / "sample_multi.tiff"))))
    tp_pdfs = [o for f in t_tp["files"] for o in f["outputs"] if o.endswith(".pdf")]
    tp_ok = t_tp["status"] == "done" and len(tp_pdfs) == 1 and t_tp["files"][0]["pages"] == 3
    if tp_ok:
        tproot = Path(t_tp["out_dir"])
        tdoc = fitz.open(str(tproot / tp_pdfs[0]))
        tp_ok = tdoc.page_count == 3 and "样张1" in re.sub(r"\s+", "", tdoc[0].get_text())
        tdoc.close()
    print("tiff→pdf(多页):", t_tp["status"], f"pages={t_tp['files'][0]['pages']}", "PASS" if tp_ok else "FAIL")

    # 2c-2) 结果直接写入用户输出文件夹（本地运行无需下载）
    cfg = requests.get(f"{BASE}/api/config", timeout=10).json()
    tdir = Path(t_batch.get("out_dir") or "")
    disk_ok = (
        tdir.exists()
        and str(tdir).startswith(str(Path(cfg["output_dir"])))
        and len(list(tdir.glob("*.pdf"))) == 3
    )
    print(f"output_dir: {cfg['output_dir']}")
    print(f"direct-to-disk: task_dir={tdir.name}, pdf_count={len(list(tdir.glob('*.pdf'))) if tdir.exists() else 0}", "PASS" if disk_ok else "FAIL")

    # 2d) 多图合并为一个 PDF（merge:true，验证多页 + 页序）
    t_m = wait_task(submit(
        "image2pdf", {"dpi": 200, "merge": True},
        stage(("sample1.png", SAMPLES / "sample1.png"),
              ("sample2.png", SAMPLES / "sample2.png"),
              ("sample1.jpg", SAMPLES / "sample1.jpg"))))
    merge_pdfs = [o for f in t_m["files"] for o in f["outputs"] if o.endswith(".pdf")]
    merge_ok = t_m["status"] == "done" and len(merge_pdfs) == 1
    if merge_ok:
        mroot = Path(t_m["out_dir"]) if t_m.get("out_dir") else (
            Path(__file__).resolve().parent.parent / "data" / t_m["id"] / "out"
        )
        mdoc = fitz.open(str(mroot / merge_pdfs[0]))
        p0 = re.sub(r"\s+", "", mdoc[0].get_text())
        p1 = re.sub(r"\s+", "", mdoc[1].get_text())
        p2 = re.sub(r"\s+", "", mdoc[2].get_text())
        # 自然排序: sample1.jpg < sample1.png < sample2.png → 页序 [样张1, 样张1, 样张2]
        merge_ok = mdoc.page_count == 3 and "样张1" in p0 and "样张2" in p2
        print(f"merge: {t_m['status']}, output={merge_pdfs[0]}, pages={mdoc.page_count}, order-check:", "PASS" if merge_ok else "FAIL")
        mdoc.close()
    else:
        print("merge: FAIL", t_m["status"], merge_pdfs)

    # 3) PDF → TIFF（回转，验证快路径） + PDF → JPG（产物 PDF 再落盘成源目录提交）
    pdf_src = stage(("sample1.pdf", pdf_path))
    t3 = wait_task(submit("pdf2tiff", {"dpi": 200}, pdf_src))
    print("pdf2tiff:", t3["status"], [o for f in t3["files"] for o in f["outputs"]])

    t4 = wait_task(submit("pdf2jpg", {"dpi": 200}, pdf_src))
    print("pdf2jpg:", t4["status"], [o for f in t4["files"] for o in f["outputs"]])

    print("== metrics ==", json.dumps(requests.get(f"{BASE}/api/metrics", timeout=10).json(), ensure_ascii=False))
    ok_all = (
        task["status"] == "done"
        and t_jpg["status"] == "done"
        and t_batch["status"] == "done"
        and disk_ok
        and t_tp["status"] == "done"
        and tp_ok
        and t_m["status"] == "done"
        and merge_ok
        and t3["status"] == "done"
        and t4["status"] == "done"
        and all_zip_ok
    )
    print("E2E 总体:", "PASS" if ok_all else "FAIL")
    return 0 if ok_all else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    finally:
        for d in STAGED:
            shutil.rmtree(d, ignore_errors=True)
