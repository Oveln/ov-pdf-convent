"""通用转换页的预览/落盘验收（对齐批量合并页的操作流）。

规则一句话：**通用转换保持源目录结构 + 原文件名，只换扩展名**（docs/对标与对齐/操作流对齐-云鼎兰台.md §6.1）；
预览接口对通用转换方向同样可用，且 `out_path` 必须与真跑逐条一致。

用法（服务需另行启动，默认 8000，可用 OV_BASE 覆盖；本次验收用 8016）：
    cd backend
    .venv\\Scripts\\python.exe scripts\\e2e_convert.py

覆盖 9 条用例：
1. image2pdf 预览 → 17 条，路径 = out/<相对目录>/<原名>.pdf
2. image2pdf（output_format=pdf，跳过 OCR）真跑 → 与预览逐条一致，且无文本层
3. png2tiff 真跑 → 目录层级与文件名原样保留，只换扩展名
4. image2pdf + merge → 单份 out/扫描A.pdf（17 页），预览同路径
5. keep_structure=false → 全部平铺到输出根
6. skip_existing=true 二次运行 → 全部跳过（status=done，产物不改）
7. pdf2png：默认每个源文件一个同名文件夹（<stem>/p001.png…）；勾 zip_output 才出 <stem>.png.zip
   （zip 内同样是 <stem>/p001.png…，预览同规则）
8. 上传模式（无 source_folder）→ 落输出根、保持原名（旧行为不变）
9. 预览的 skipped / out_root 字段与实际输出目录一致
"""
from __future__ import annotations

import json
import os
import re
import shutil
import time
import zipfile
from pathlib import Path

import pymupdf as fitz
import requests

BASE = (os.environ.get("OV_BASE") or "http://127.0.0.1:8000").rstrip("/")
ROOT = Path(__file__).resolve().parent.parent
NAMING = ROOT / "data" / "naming"
SRC = NAMING / "扫描A"
SAMPLES = ROOT / "data" / "samples"
ARCHIVE = SAMPLES / "archive"

OUT1 = NAMING / "conv1_image2pdf"
OUT2 = NAMING / "conv2_png2tiff"
OUT3 = NAMING / "conv3_merge"
OUT4 = NAMING / "conv4_flat"
OUT5 = NAMING / "conv5_skip"
OUT6 = NAMING / "conv6_pdf2png"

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
    if (SRC / "项目01" / "001-002-0001").is_dir() and len(list(SRC.rglob("*.png"))) >= 17:
        print(f"沿用已有测试数据：{SRC}")
    else:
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
        print(f"测试数据：{SRC}（共 17 页）")
    for out in (OUT1, OUT2, OUT3, OUT4, OUT5, OUT6):
        shutil.rmtree(out, ignore_errors=True)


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


def text_len(path: Path) -> int:
    doc = fitz.open(str(path))
    try:
        return sum(len(re.sub(r"\s+", "", p.get_text())) for p in doc)
    finally:
        doc.close()


def opts(out: Path, **extra) -> dict:
    base = {
        "dpi": 120,
        "jpeg_quality": 75,
        "keep_structure": True,
        "output_dir": str(out),
    }
    base.update(extra)
    return base


EXPECT_CONVERT = sorted(
    [
        "项目01/001-002-0001/p01.pdf",
        "项目01/001-002-0001/p02.pdf",
        "项目01/001-002-0001/p03.pdf",
        "项目01/001-002-0001/p04.pdf",
        "项目01/001-002-0001/p05.pdf",
        "项目01/001-002-0001/p06.pdf",
        "项目01/001-002-0001/p07.pdf",
        "项目01/001-002-0001/p08.pdf",
        "项目01/001-002-0001/p09.pdf",
        "项目01/001-002-0001/p10.pdf",
        "项目01/001-002-0002/p01.pdf",
        "项目01/001-002-0002/p02.pdf",
        "项目01/001-002-0002/p03.pdf",
        "项目01/001-002-0002/p04.pdf",
        "项目01/001-002-0002/p05.pdf",
        "散图/s01.pdf",
        "散图/s02.pdf",
    ]
)


# ---------------------------------------------------------------- 用例


def case1_preview() -> None:
    section("用例1：image2pdf 预览（保持目录结构与原文件名）")
    pv = preview("image2pdf", opts(OUT1, output_format="pdf"), str(SRC))
    check(pv["total_groups"] == 17, "预览 17 条产物", pv["total_groups"])
    check(pv["total_pages"] == 17, "预览合计 17 页", pv["total_pages"])
    check(preview_paths(pv, OUT1) == EXPECT_CONVERT, "预览路径 = <相对目录>/<原名>.pdf",
          preview_paths(pv, OUT1)[:3])
    check(all(g["status"] == "new" for g in pv["groups"]), "全部状态 new（输出目录已清空）")
    check(str(pv["out_root"]) == str(OUT1), "out_root = 指定输出目录", pv["out_root"])


def case2_run_image2pdf() -> None:
    section("用例2：image2pdf（普通PDF，跳过 OCR）真跑，与预览一致")
    o = opts(OUT1, output_format="pdf")
    pv = preview("image2pdf", o, str(SRC))
    tid = create_task("image2pdf", o, str(SRC))
    t = wait_task(tid)
    check(t["status"] == "done", "任务完成", t["status"])
    check(rel_files(OUT1) == EXPECT_CONVERT, "落盘文件与预期一致（17 个）", rel_files(OUT1)[:3])
    check(rel_files(OUT1) == preview_paths(pv, OUT1), "落盘 == 预览")
    first = OUT1 / "项目01" / "001-002-0001" / "p01.pdf"
    check(page_count(first) == 1, "p01.pdf 1 页", page_count(first))
    check(text_len(first) == 0, "普通PDF 无文本层（跳过 OCR）", text_len(first))


def case3_png2tiff() -> None:
    section("用例3：png2tiff 保持目录结构与文件名")
    o = opts(OUT2)
    pv = preview("png2tiff", o, str(SRC))
    tid = create_task("png2tiff", o, str(SRC))
    t = wait_task(tid)
    check(t["status"] == "done", "任务完成", t["status"])
    expect = [p.replace(".pdf", ".tiff") for p in EXPECT_CONVERT]
    check(rel_files(OUT2) == expect, "17 个 .tiff，目录层级原样保留", rel_files(OUT2)[:3])
    check(rel_files(OUT2) == preview_paths(pv, OUT2), "落盘 == 预览")


def case4_merge() -> None:
    section("用例4：image2pdf + merge → 单份 <源目录名>.pdf")
    o = opts(OUT3, output_format="pdf", merge=True)
    pv = preview("image2pdf", o, str(SRC))
    check(pv["total_groups"] == 1, "预览只有 1 份产物", pv["total_groups"])
    check(preview_paths(pv, OUT3) == ["扫描A.pdf"], "预览路径 = 扫描A.pdf", preview_paths(pv, OUT3))
    tid = create_task("image2pdf", o, str(SRC))
    t = wait_task(tid)
    check(t["status"] == "done", "任务完成", t["status"])
    check(rel_files(OUT3) == ["扫描A.pdf"], "落盘仅 扫描A.pdf", rel_files(OUT3))
    check(page_count(OUT3 / "扫描A.pdf") == 17, "合并 PDF 17 页", page_count(OUT3 / "扫描A.pdf"))


def case5_flat() -> None:
    section("用例5：keep_structure=false → 全部平铺（同名自动加 _2，不互相覆盖）")
    o = opts(OUT4, output_format="pdf", keep_structure=False)
    pv = preview("image2pdf", o, str(SRC))
    ppaths = preview_paths(pv, OUT4)
    check(all("/" not in p for p in ppaths), "预览路径全部在输出根", ppaths[:3])
    check(len(ppaths) == 17 and len(set(ppaths)) == 17, "预览 17 条且互不重名", len(set(ppaths)))
    tid = create_task("image2pdf", o, str(SRC))
    t = wait_task(tid)
    check(t["status"] == "done", "任务完成", t["status"])
    names = rel_files(OUT4)
    check(len(names) == 17 and all("/" not in n for n in names), "17 个文件全部在输出根", names[:3])
    check("p01.pdf" in names and "p01_2.pdf" in names, "不同目录的同名文件分成 p01 / p01_2", names[:5])
    check(names == ppaths, "落盘 == 预览")


def case6_skip_existing() -> None:
    section("用例6：skip_existing 二次运行 → 全部跳过")
    o = opts(OUT5, output_format="pdf", skip_existing=True, overwrite=False)
    tid = create_task("image2pdf", o, str(SRC))
    wait_task(tid)
    before = {p: p.stat().st_mtime for p in OUT5.rglob("*.pdf")}
    pv = preview("image2pdf", o, str(SRC))
    check(pv["skipped"] == 17, "预览 17 条全为 skip", pv["skipped"])
    tid = create_task("image2pdf", o, str(SRC))
    t = wait_task(tid)
    check(t["status"] == "done", "二次任务仍完成（跳过视为成功）", t["status"])
    check(all(f["status"] == "skipped" for f in t["files"]), "逐文件状态全是 skipped",
          [f["status"] for f in t["files"]][:3])
    after = {p: p.stat().st_mtime for p in OUT5.rglob("*.pdf")}
    check(before == after, "已存在文件未被改写")


def case7_pdf2png() -> None:
    section("用例7：pdf2png —— 默认每个 PDF 一个同名文件夹；勾 zip_output 才打包")
    OUT6.mkdir(parents=True, exist_ok=True)
    src_dir = OUT6 / "src"
    shutil.rmtree(src_dir, ignore_errors=True)
    src_dir.mkdir(parents=True)
    # 单页 PDF
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((72, 96), "single page")
    doc.save(str(src_dir / "single.pdf"))
    doc.close()
    # 多页 PDF（3 页）
    doc = fitz.open()
    for i in range(3):
        page = doc.new_page(width=595, height=842)
        page.insert_text((72, 96), f"page {i + 1}")
    doc.save(str(src_dir / "multi.pdf"))
    doc.close()

    want_loose = ["multi/p001.png", "multi/p002.png", "multi/p003.png", "single/p001.png"]

    # ① 默认（zip_output 缺省 False）：每个 PDF 一个同名文件夹、页名 p001…
    out = OUT6 / "out"
    shutil.rmtree(out, ignore_errors=True)
    o = opts(out)
    pv = preview("pdf2png", o, str(src_dir))
    # 预览每个输入文件只报 1 条 → 多页源取第一页作代表路径
    check(preview_paths(pv, out) == ["multi/p001.png", "single/p001.png"],
          "预览：每个源文件一个文件夹、取第一页作代表", preview_paths(pv, out))
    tid = create_task("pdf2png", o, str(src_dir))
    t = wait_task(tid)
    check(t["status"] == "done", "任务完成", t["status"])
    check(rel_files(out) == want_loose, "落盘 == 预览", rel_files(out))

    # ② 勾「压缩成 ZIP」：多页源出 zip，单页仍单文件
    out_zip = OUT6 / "out_zip"
    shutil.rmtree(out_zip, ignore_errors=True)
    o2 = opts(out_zip, zip_output=True)
    pv2 = preview("pdf2png", o2, str(src_dir))
    check(preview_paths(pv2, out_zip) == ["multi.png.zip", "single.png"],
          "预览：多页 zip、单页 png", preview_paths(pv2, out_zip))
    tid2 = create_task("pdf2png", o2, str(src_dir))
    t2 = wait_task(tid2)
    check(t2["status"] == "done", "zip 任务完成", t2["status"])
    check(rel_files(out_zip) == ["multi.png.zip", "single.png"], "zip 落盘 == 预览",
          rel_files(out_zip))
    with zipfile.ZipFile(out_zip / "multi.png.zip") as zf:
        names = sorted(zf.namelist())
    check(names == ["multi/p001.png", "multi/p002.png", "multi/p003.png"],
          "zip 内 3 张图（与不压缩时同结构）", names)


def case8_upload() -> None:
    section("用例8：上传模式（无 source_folder）落输出根，旧行为不变")
    out = OUT6 / "up"
    shutil.rmtree(out, ignore_errors=True)
    srcs = sorted((SRC / "散图").glob("*.png"))
    o = {"dpi": 120, "jpeg_quality": 75, "output_format": "pdf", "output_dir": str(out)}
    tid = create_upload_task("image2pdf", o, srcs)
    t = wait_task(tid)
    check(t["status"] == "done", "任务完成", t["status"])
    check(rel_files(out) == ["s01.pdf", "s02.pdf"], "落盘根目录、保持原名", rel_files(out))


def case9_preview_api_guard() -> None:
    section("用例9：预览接口对通用方向开放，参数校验仍生效")
    pv = preview("png2tiff", opts(OUT2), str(SRC))
    check(pv["total_groups"] == 17, "png2tiff 预览可用", pv["total_groups"])
    r = requests.post(
        f"{BASE}/api/tasks/preview",
        json={"target": "nope", "source_folder": str(SRC), "options": {}},
        timeout=30,
    )
    check(r.status_code == 400, "未知 target → 400", r.status_code)
    r = requests.post(f"{BASE}/api/tasks/preview", json={"target": "image2pdf"}, timeout=30)
    check(r.status_code == 400, "缺 source_folder → 400", r.status_code)


def main() -> int:
    print(f"服务地址：{BASE}")
    try:
        requests.get(f"{BASE}/api/system", timeout=5)
    except Exception as e:  # noqa: BLE001
        print(f"服务未就绪：{e}")
        return 2
    prepare_data()
    case1_preview()
    case2_run_image2pdf()
    case3_png2tiff()
    case4_merge()
    case5_flat()
    case6_skip_existing()
    case7_pdf2png()
    case8_upload()
    case9_preview_api_guard()
    print(f"\n合计 {CHECKS} 项，失败 {len(FAILS)} 项")
    if FAILS:
        for f in FAILS:
            print(f"  - {f}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
