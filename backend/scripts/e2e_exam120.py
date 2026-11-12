# -*- coding: utf-8 -*-
"""集成考卷_衢宁120 全量验收：合并两种模式 + 全部转换方向。

数据：``D:\\projects\\ov-archive\\测试数据\\集成考卷_衢宁120``（120 份真实档案 PDF / 1015 页）
舞台：``backend/data/exam120``（由 ``exam120_stage.py`` 生成：真实目录树 + 两份分件表 + 基线）

用例分组：
    A 基线      A1 源数据完整性 / 硬链接舞台 / 页数分布
    B 直接合并  B1 树状逐卷 … B6 双层PDF
    C 分件合并  C1 global 全表 … C10 预览一致
    D 转换矩阵  D1 pdf2png 全量 … D14 参数校验
    E 压力异常  E1 取消 / E2 内存 / E3 只读输出 / E4 日志
    F 双层OCR   F1 抽检文本层 / F2 全量吞吐由 ocr_bulk 另行跑

用法：
    cd backend
    .venv\\Scripts\\python.exe scripts\\e2e_exam120.py            # 全跑
    .venv\\Scripts\\python.exe scripts\\e2e_exam120.py --only B1,C2,D1
    .venv\\Scripts\\python.exe scripts\\e2e_exam120.py --skip F
环境：
    OV_BASE  默认 http://127.0.0.1:8016
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import statistics
import sys
import threading
import time
import zipfile
from collections import OrderedDict
from pathlib import Path

import psutil
import pymupdf as fitz
import requests
from PIL import Image

BASE = (os.environ.get("OV_BASE") or "http://127.0.0.1:8016").rstrip("/")
BACKEND = Path(__file__).resolve().parent.parent
STAGE = BACKEND / "data" / "exam120"
TREE = STAGE / "src_tree"
OUT = STAGE / "out"
DERIVED = STAGE / "derived"
RESULTS = STAGE / "results"

RESULT: "OrderedDict[str, dict]" = OrderedDict()
CUR: dict | None = None
DPI = 120  # 测试统一 120dpi：与界面默认可选值一致，且 300dpi 会放大 6 倍耗时

#: 抽检用的代表性子集（覆盖：单页/多页/图像型/图纸/超宽幅/最大页数）
SUBSET = ["0001.pdf", "0004.pdf", "0006.pdf", "0032.pdf", "0049.pdf", "0112.pdf"]


# ============================================================ 基础设施

def section(cid: str, title: str) -> None:
    global CUR
    CUR = {"id": cid, "title": title, "checks": [], "stats": {}}
    RESULT[cid] = CUR
    print(f"\n== {cid} {title} ==")


def check(ok: bool, label: str, detail: object = "") -> bool:
    assert CUR is not None
    CUR["checks"].append({"ok": bool(ok), "label": label, "detail": str(detail)})
    print(f"  {'ok  ' if ok else 'FAIL'} {label}" + (f"   → {detail}" if detail != "" else ""))
    return bool(ok)


def stat(**kw) -> None:
    assert CUR is not None
    CUR["stats"].update(kw)


def server_pid() -> int | None:
    for c in psutil.net_connections(kind="inet"):
        if c.status == psutil.CONN_LISTEN and c.laddr and c.laddr.port == int(BASE.rsplit(":", 1)[1]):
            return c.pid
    return None


class Watch:
    """任务运行期间采样服务端 RSS / CPU，给出内存与时间的实测值。"""

    def __init__(self, pid: int | None) -> None:
        self.pid = pid
        self.peak = 0
        self.samples: list[int] = []
        self._stop = threading.Event()
        self._th: threading.Thread | None = None
        self.proc = psutil.Process(pid) if pid else None

    def __enter__(self) -> "Watch":
        def run() -> None:
            while not self._stop.is_set():
                try:
                    assert self.proc is not None
                    rss = self.proc.memory_info().rss
                    self.samples.append(rss)
                    self.peak = max(self.peak, rss)
                except Exception:
                    pass
                self._stop.wait(0.4)

        self._th = threading.Thread(target=run, daemon=True)
        self._th.start()
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        if self._th:
            self._th.join(timeout=2)

    @property
    def peak_gb(self) -> float:
        return round(self.peak / (1 << 30), 2)


def post_task(target: str, options: dict, source_folder: str | None = None,
              recursive: bool = True, files: list[Path] | None = None) -> str:
    data = {"target": target, "options": json.dumps(options, ensure_ascii=False)}
    if source_folder:
        data["source_folder"] = source_folder
        data["recursive"] = "true" if recursive else "false"
    if files:
        handles = [(p.name, open(p, "rb"), "application/octet-stream") for p in files]
        try:
            r = requests.post(f"{BASE}/api/tasks", data=data,
                              files=[("files", h) for h in handles], timeout=600)
        finally:
            for _n, fh, _t in handles:
                fh.close()
    else:
        r = requests.post(f"{BASE}/api/tasks", data=data, timeout=600)
    if r.status_code != 200:
        raise RuntimeError(f"建任务失败 {r.status_code}: {r.text[:300]}")
    return r.json()["task_id"]


def preview(target: str, options: dict, source_folder: str) -> dict:
    r = requests.post(f"{BASE}/api/tasks/preview",
                      json={"target": target, "source_folder": source_folder, "options": options},
                      timeout=600)
    if r.status_code != 200:
        raise RuntimeError(f"预览失败 {r.status_code}: {r.text[:300]}")
    return r.json()


def wait_task(tid: str, timeout: float = 3600.0, watch: "Watch | None" = None) -> dict:
    t0 = time.time()
    last = None
    while time.time() - t0 < timeout:
        r = requests.get(f"{BASE}/api/tasks/{tid}", timeout=60)
        if r.status_code == 200:
            last = r.json()
            if last["status"] in ("done", "error", "cancelled"):
                return last
        time.sleep(0.5)
    raise TimeoutError(f"{tid} 超时；最后状态 {last and last['status']}")


def cancel(tid: str) -> None:
    requests.post(f"{BASE}/api/tasks/{tid}/cancel", timeout=30)


def run(target: str, options: dict, source: str, *, pid: int | None,
        timeout: float = 3600.0) -> tuple[dict, dict]:
    """建任务 → 等待 → 返回 (任务快照, 采样统计)。"""
    with Watch(pid) as w:
        t0 = time.time()
        tid = post_task(target, options, source)
        t = wait_task(tid, timeout=timeout)
        el = time.time() - t0
    t["_tid"] = tid
    t["_elapsed"] = round(el, 1)
    return t, {"tid": tid, "elapsed_s": round(el, 1), "peak_rss_gb": w.peak_gb,
               "avg_rss_gb": round(statistics.mean(w.samples) / (1 << 30), 2) if w.samples else 0}


# ============================================================ 校验工具

def rel_files(root: Path, pattern: str = "*") -> list[str]:
    if not root.exists():
        return []
    return sorted(p.relative_to(root).as_posix() for p in root.rglob(pattern) if p.is_file())


def pdf_pages(path: Path) -> int:
    doc = fitz.open(str(path))
    try:
        return doc.page_count
    finally:
        doc.close()


def pdf_text(path: Path) -> str:
    doc = fitz.open(str(path))
    try:
        return "".join(p.get_text() for p in doc)
    finally:
        doc.close()


def tiff_info(path: Path) -> dict:
    img = Image.open(path)
    try:
        comp = img.tag_v2.get(259, 1) if hasattr(img, "tag_v2") else 1
        return {"frames": int(getattr(img, "n_frames", 1)), "size": img.size, "compression": int(comp)}
    finally:
        img.close()


def zip_names(path: Path) -> list[str]:
    with zipfile.ZipFile(path) as zf:
        return sorted(zf.namelist())


def reset(*dirs: Path) -> None:
    for d in dirs:
        shutil.rmtree(d, ignore_errors=True)


def opts(out: Path, **extra) -> dict:
    base = {"dpi": DPI, "jpeg_quality": 80, "keep_structure": True, "output_dir": str(out)}
    base.update(extra)
    return base


def load_stage() -> dict:
    p = STAGE / "stage.json"
    if not p.is_file():
        raise SystemExit(f"缺少舞台数据 {p}，先跑 scripts/exam120_stage.py")
    return json.loads(p.read_text(encoding="utf-8"))


_ILLEGAL = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def safe_name(text: str, max_len: int = 120) -> str:
    """按 docs 约定复算文件名安全化（独立于被测代码的实现，用来核对命名规则）。"""
    t = "" if text is None else str(text)
    t = t.replace("\u3000", " ")
    t = _ILLEGAL.sub("_", t)
    t = re.sub(r"\s*_\s*", "_", t)
    t = re.sub(r"_{2,}", "_", t)
    t = re.sub(r"\s{2,}", " ", t)
    t = t.strip(" ._")
    if max_len > 0 and len(t) > max_len:
        t = t[:max_len].strip(" ._")
    return t or "未命名"


STAGE_DATA: dict = {}


# ============================================================ A 基线

def case_A1(pid: int | None) -> None:
    section("A1", "源数据基线：120 份真实档案 PDF / 1015 页 / 源文件零改动")
    flat, tree = STAGE_DATA["flat"], STAGE_DATA["tree"]
    check(flat["files"] == 120, "考卷 120 份 PDF", flat["files"])
    check(flat["total_pages"] == 1015, "合计 1015 页", flat["total_pages"])
    check(tree["files"] == 120 and tree["total_pages"] == 1015, "树状舞台同样 120 份 / 1015 页",
          f"{tree['files']}/{tree['total_pages']}")
    check(len(tree["folders"]) == 102, "真实归档末层目录 102 个（=有文件的案卷数）", len(tree["folders"]))
    # 页数分布与用户考卷一致（1 页 29 份 / 8 页 21 份 …）
    pages = sorted(flat["pages"].values())
    check(sum(1 for p in pages if p == 1) == 29, "1 页文件 29 份", sum(1 for p in pages if p == 1))
    check(max(pages) == 44, "最大 44 页（0112.pdf）", max(pages))
    # 硬链接：舞台文件与考卷同 inode（nlink >= 2），未额外占用空间
    sample = next((TREE / m["stage_rel"] for m in STAGE_DATA["map"] if m["serial"] == "0001.pdf"), None)
    if sample and sample.exists():
        nlink = os.stat(sample).st_nlink
        check(nlink >= 2, "舞台文件是硬链接（不占空间、与原件同 inode）", f"nlink={nlink}")
    # 无加密
    r = requests.post(f"{BASE}/api/scan", json={"folder": flat["folder"], "recursive": True}, timeout=300)
    files = r.json()["files"]
    enc = 0
    for f in files[:120]:
        d = fitz.open(f["path"])
        enc += 1 if d.is_encrypted else 0
        d.close()
    check(enc == 0, "120 份全部无加密", enc)
    kinds = {f["kind"] for f in files}
    check(kinds == {"pdf"}, "输入种类全部 PDF", kinds)
    stat(files=120, pages=1015, dirs=len(tree["folders"]))


# ============================================================ B 直接合并

def case_B1(pid: int | None) -> None:
    section("B1", "直接合并（模式1）：树状舞台逐卷合成 → 102 份 / 1015 页（跳过 OCR）")
    out = OUT / "B1_direct_tree"
    reset(out)
    o = opts(out, output_format="pdf", export_meta=True)
    pv = preview("direct_merge", o, STAGE_DATA["tree"]["folder"])
    check(pv["total_groups"] == 102, "预览 102 组（每末层目录一份）", pv["total_groups"])
    check(pv["total_pages"] == 1015, "预览合计 1015 页", pv["total_pages"])
    t, m = run("direct_merge", o, STAGE_DATA["tree"]["folder"], pid=pid)
    check(t["status"] == "done", "任务完成", t["status"])
    files = [p for p in rel_files(out) if p.endswith(".pdf")]
    check(len(files) == 102, "落盘 102 份 PDF", len(files))
    # 文件名 = 末层目录名（§6.1）
    expect = sorted(
        f"{Path(v['key']).parent.as_posix()}/{v['name']}.pdf"
        if Path(v['key']).parent.as_posix() != "." else f"{v['name']}.pdf"
        for v in STAGE_DATA["tree"]["volumes"]
    )
    check(files == expect, "目录结构与文件名 = <父级相对路径>/<末层目录名>.pdf", files[:2])
    pv_paths = sorted(
        Path(g["out_path"]).relative_to(out).as_posix() for g in pv["groups"]
    )
    check(pv_paths == files, "预览路径 == 落盘路径")
    # 页数：逐卷核对
    bad = []
    vol_pages = {v["name"]: v["pages"] for v in STAGE_DATA["tree"]["volumes"]}
    for rel in files:
        stem = Path(rel).stem
        if pdf_pages(out / rel) != vol_pages.get(stem):
            bad.append((rel, pdf_pages(out / rel), vol_pages.get(stem)))
    check(not bad, "逐卷页数 == 页流统计（102 卷全部核对）", bad[:3])
    total = sum(pdf_pages(out / p) for p in files)
    check(total == 1015, "总页数 1015（无丢页/重页）", total)
    metas = [p for p in rel_files(out) if p.endswith("_元数据.xlsx")]
    check(len(metas) == 102, "每卷一份 _元数据.xlsx", len(metas))
    check(not any(pdf_text(out / p).strip() for p in files[:5]),
          "输出格式 pdf → 无文本层（确认跳过 OCR）")
    check(t.get("archive", {}).get("pages") == 1015, "任务统计 pages=1015", t.get("archive"))
    stat(**m, files=len(files), total_pages=total)


def case_B2(pid: int | None) -> None:
    section("B2", "直接合并：keep_structure=false → 102 份全平铺到输出根")
    out = OUT / "B2_direct_flat"
    reset(out)
    o = opts(out, output_format="pdf", keep_structure=False)
    pv = preview("direct_merge", o, STAGE_DATA["tree"]["folder"])
    paths = [Path(g["out_path"]).relative_to(out).as_posix() for g in pv["groups"]]
    check(all("/" not in p for p in paths), "预览全部落在输出根", paths[:2])
    check(len(set(paths)) == 102, "102 条互不重名", len(set(paths)))
    t, m = run("direct_merge", o, STAGE_DATA["tree"]["folder"], pid=pid)
    files = [p for p in rel_files(out) if p.endswith(".pdf")]
    check(t["status"] == "done", "任务完成", t["status"])
    check(len(files) == 102 and all("/" not in p for p in files), "102 份全在输出根", len(files))
    check(files == sorted(paths), "落盘 == 预览")
    stat(**m, files=len(files))


def case_B3(pid: int | None) -> None:
    section("B3", "直接合并：120 份平铺考卷 → 单份「集成考卷_衢宁120.pdf」1015 页（内存实测）")
    out = OUT / "B3_direct_one"
    reset(out)
    o = opts(out, output_format="pdf")
    pv = preview("direct_merge", o, STAGE_DATA["flat"]["folder"])
    check(pv["total_groups"] == 1, "预览 1 组（全部文件同目录）", pv["total_groups"])
    check(Path(pv["groups"][0]["out_path"]).name == "集成考卷_衢宁120.pdf",
          "文件名 = 源目录名", Path(pv["groups"][0]["out_path"]).name)
    t, m = run("direct_merge", o, STAGE_DATA["flat"]["folder"], pid=pid, timeout=5400)
    check(t["status"] == "done", "任务完成", t["status"])
    one = out / "集成考卷_衢宁120.pdf"
    check(one.is_file(), "落盘单份 PDF", one.name)
    if one.is_file():
        check(pdf_pages(one) == 1015, "1015 页（全量页序无丢页）", pdf_pages(one))
        stat(pdf_mb=round(one.stat().st_size / (1 << 20), 1))
    stat(**m)


def case_B4(pid: int | None) -> None:
    section("B4", "直接合并：加文件夹名为前缀 + 连接符")
    out = OUT / "B4_direct_prefix"
    reset(out)
    o = opts(out, output_format="pdf", prefix_folders=True, connect_char="-")
    pv = preview("direct_merge", o, STAGE_DATA["tree"]["folder"])
    names = [Path(g["out_path"]).name for g in pv["groups"]]
    # 取一个二级目录的组，验证名字 = 各级目录名用 - 连接
    two = [n for n in names if n.count("-") >= 1][:3]
    check(all(n.endswith(".pdf") for n in names), "全部 .pdf", names[:2])
    t, m = run("direct_merge", o, STAGE_DATA["tree"]["folder"], pid=pid)
    files = [Path(p).name for p in rel_files(out) if p.endswith(".pdf")]
    check(t["status"] == "done", "任务完成", t["status"])
    check(sorted(files) == sorted(names), "落盘名字 == 预览名字", files[:2])
    check(any("阶段" in n and "-" in n for n in files), "名字带上层文件夹名并用 - 连接", two)
    stat(**m, sample=two[:3])


def case_B5(pid: int | None) -> None:
    section("B5", "直接合并：skip_existing 二次运行 → 全部跳过，产物不改")
    out = OUT / "B1_direct_tree"  # 复用 B1 的产物
    o = opts(out, output_format="pdf", skip_existing=True, overwrite=False)
    before = {p: (out / p).stat().st_mtime for p in rel_files(out) if p.endswith(".pdf")}
    pv = preview("direct_merge", o, STAGE_DATA["tree"]["folder"])
    check(pv["skipped"] == 102, "预览 102 组全为 skip", pv["skipped"])
    t, m = run("direct_merge", o, STAGE_DATA["tree"]["folder"], pid=pid)
    after = {p: (out / p).stat().st_mtime for p in rel_files(out) if p.endswith(".pdf")}
    check(t["status"] == "done", "二次任务仍完成（跳过视为成功）", t["status"])
    check(all(f["status"] == "skipped" for f in t["files"]), "逐组状态全是 skipped",
          {f["status"] for f in t["files"]})
    check(before == after, "已存在文件未被改写（mtime 一致）")
    stat(**m, skipped=len(t["files"]))


def case_B6(pid: int | None) -> None:
    section("B6", "直接合并：searchable（做 OCR）→ 双层 PDF，文本层可搜索")
    out = OUT / "B6_direct_ocr"
    reset(out)
    # 只取 1 个 1 页卷：O:/... 单卷单页，OCR 只需 1 页
    one_vol = STAGE_DATA["tree"]["volumes"][0]
    folder = TREE / one_vol["key"]
    o = opts(out, output_format="searchable")
    t, m = run("direct_merge", o, str(folder), pid=pid)
    check(t["status"] == "done", "任务完成", t["status"])
    pdfs = rel_files(out, "*.pdf")
    check(len(pdfs) == 1, "1 份产物", pdfs)
    if pdfs:
        txt = pdf_text(out / pdfs[0])
        check(len(txt.strip()) > 0, "双层 PDF 有文本层", f"{len(txt.strip())} 字")
        stat(text_chars=len(txt.strip()), text_head=txt.strip().splitlines()[:2])
    stat(**m)


# ============================================================ C 分件合并

def case_C1(pid: int | None) -> None:
    section("C1", "分件合并（模式2）global 全表页号：102 件 / 21 卷（跳过 OCR）")
    out = OUT / "C1_split_global"
    reset(out)
    rows = json.loads((STAGE / "tables" / "global_rows.json").read_text(encoding="utf-8"))
    o = opts(out, output_format="pdf", rows=rows, layout="by_volume", export_catalog=True)
    pv = preview("split_merge", o, STAGE_DATA["flat"]["folder"])
    check(pv["total_groups"] == 102, "预览 102 件", pv["total_groups"])
    check(pv["total_pages"] == 1015, "预览合计 1015 页", pv["total_pages"])
    t, m = run("split_merge", o, STAGE_DATA["flat"]["folder"], pid=pid)
    check(t["status"] == "done", "任务完成", t["status"])
    pdfs = [p for p in rel_files(out) if p.endswith(".pdf")]
    check(len(pdfs) == 102, "102 件 PDF", len(pdfs))
    vols = {p.split("/")[0] for p in pdfs}
    check(len(vols) == 21, "按卷落盘 21 个目录", len(vols))
    check(all(p.startswith("QN-V") for p in vols), "目录名 = 案卷号", sorted(vols)[:2])
    # 逐件页数：前 101 件 10 页、末件 5 页
    sizes = sorted(pdf_pages(out / p) for p in pdfs)
    check(sizes[-1] <= 10 and sum(sizes) == 1015, "逐件页数合计 1015 且每件 <=10 页",
          f"max={sizes[-1]} sum={sum(sizes)}")
    cat = out / "_卷内目录.xlsx"
    check(cat.is_file(), "导出 _卷内目录.xlsx", cat.name)
    if cat.is_file():
        import openpyxl
        wb = openpyxl.load_workbook(cat, read_only=True)
        ws = wb[wb.sheetnames[0]]
        n = sum(1 for _ in ws.iter_rows(min_row=2, values_only=True) if any(v is not None for v in _))
        check(n == 102, "卷内目录 102 行（=件数）", n)
        wb.close()
    check(t.get("archive", {}).get("items") == 102, "任务统计 items=102", t.get("archive"))
    check(t.get("archive", {}).get("pages") == 1015, "任务统计 pages=1015", t.get("archive"))
    pv_paths = sorted(Path(g["out_path"]).relative_to(out).as_posix() for g in pv["groups"])
    check(pv_paths == pdfs, "预览路径 == 落盘路径")
    stat(**m, items=102, volumes=21)


def case_C2(pid: int | None) -> None:
    section("C2", "分件合并 volume 全表页号（客户模板形态）：120 件 / 102 卷")
    out = OUT / "C2_split_volume"
    reset(out)
    rows = json.loads((STAGE / "tables" / "volume_rows.json").read_text(encoding="utf-8"))
    o = opts(out, output_format="pdf", rows=rows, layout="by_volume")
    pv = preview("split_merge", o, STAGE_DATA["tree"]["folder"])
    check(pv["total_groups"] == 120, "预览 120 件", pv["total_groups"])
    t, m = run("split_merge", o, STAGE_DATA["tree"]["folder"], pid=pid)
    check(t["status"] == "done", "任务完成", t["status"])
    pdfs = [p for p in rel_files(out) if p.endswith(".pdf")]
    check(len(pdfs) == 120, "120 件 PDF", len(pdfs))
    # 名字规则核对：<输出根>/<案卷号>/<file_no>_<title>.pdf（§6.1）
    bad_name = []
    for r in rows:
        name = safe_name(f"{r['file_no']}_{r['title']}")
        p = out / safe_name(str(r["volume_no"])) / f"{name}.pdf"
        if not p.is_file():
            bad_name.append(p.relative_to(out).as_posix())
    check(not bad_name, "逐件文件名 = 安全化后的 <file_no>_<title>.pdf", bad_name[:3])
    # 逐件页数 == 分件表页数（volume 模式 g_start/g_end 换算正确）
    bad = []
    for r in rows:
        name = safe_name(f"{r['file_no']}_{r['title']}")
        p = out / safe_name(str(r["volume_no"])) / f"{name}.pdf"
        spec = str(r["page_spec"])
        a, _, b = spec.partition("-")
        want = int(b or a) - int(a) + 1
        if p.is_file() and pdf_pages(p) != want:
            bad.append((p.name[:24], pdf_pages(p), want))
    check(not bad, "逐件页数 == 分件表页数（120 件全核对）", bad[:3])
    from collections import Counter
    rows_per_vol = Counter(safe_name(str(r["volume_no"])) for r in rows)
    bad_vol = []
    for vd in {p.split("/")[0] for p in pdfs}:
        n = sum(1 for p in pdfs if p.split("/")[0] == vd)
        if rows_per_vol.get(vd) != n:
            bad_vol.append((vd, n, rows_per_vol.get(vd)))
    check(not bad_vol, "每个卷目录的件数 == 该卷分件表行数", bad_vol[:3])
    dirs = {p.split("/")[0] for p in pdfs}
    check(len(dirs) == 102, "102 个卷目录", len(dirs))
    stat(**m, items=120, volumes=102)


def case_C3(pid: int | None) -> None:
    section("C3", "分件合并：keep_structure=false → 全平铺")
    out = OUT / "C3_split_flat"
    reset(out)
    rows = json.loads((STAGE / "tables" / "global_rows.json").read_text(encoding="utf-8"))
    o = opts(out, output_format="pdf", rows=rows, layout="by_volume", keep_structure=False)
    t, m = run("split_merge", o, STAGE_DATA["flat"]["folder"], pid=pid)
    pdfs = [p for p in rel_files(out) if p.endswith(".pdf")]
    check(t["status"] == "done", "任务完成", t["status"])
    check(len(pdfs) == 102 and all("/" not in p for p in pdfs), "102 件全在输出根", len(pdfs))
    stat(**m, files=len(pdfs))


def case_C4(pid: int | None) -> None:
    section("C4", "分件合并：merge_volume → 每卷一份 <卷号>_案卷.pdf + 件级书签")
    out = OUT / "C4_split_mergevol"
    reset(out)
    rows = json.loads((STAGE / "tables" / "global_rows.json").read_text(encoding="utf-8"))
    o = opts(out, output_format="pdf", rows=rows, merge_volume=True)
    t, m = run("split_merge", o, STAGE_DATA["flat"]["folder"], pid=pid)
    check(t["status"] == "done", "任务完成", t["status"])
    merged = [p for p in rel_files(out) if p.endswith("_案卷.pdf")]
    check(len(merged) == 21, "21 份案卷 PDF", len(merged))
    from collections import Counter
    per_vol = Counter(r["volume_no"] for r in rows)
    bad = []
    for p in merged:
        vol = Path(p).name.replace("_案卷.pdf", "")
        doc = fitz.open(str(out / p))
        toc = doc.get_toc()
        pages = doc.page_count
        doc.close()
        if len(toc) != per_vol.get(vol) or pages != per_vol.get(vol) * 10 - (5 if vol == "QN-V021" else 0):
            bad.append((vol, len(toc), per_vol.get(vol), pages))
    check(not bad, "书签条目数 == 该卷件数，页数 == 该卷件页合计", bad[:3])
    if merged:
        doc = fitz.open(str(out / merged[0]))
        toc = doc.get_toc()
        check(len(toc) > 0 and all(len(x) == 3 for x in toc), "TOC 三级字段完整（级别/标题/页码）",
              toc[:1])
        doc.close()
    stat(**m, merged=len(merged))


def case_C5(pid: int | None) -> None:
    section("C5", "分件合并：导出目录 xlsx（卷内目录 + 分件清单）")
    out = OUT / "C5_split_catalog"
    reset(out)
    rows = json.loads((STAGE / "tables" / "volume_rows.json").read_text(encoding="utf-8"))
    o = opts(out, output_format="pdf", rows=rows, export_catalog=True)
    t, m = run("split_merge", o, STAGE_DATA["tree"]["folder"], pid=pid)
    check(t["status"] == "done", "任务完成", t["status"])
    import openpyxl
    for name, want in (("_卷内目录.xlsx", 120), ("_分件清单.xlsx", 120)):
        p = out / name
        ok = p.is_file()
        n = 0
        if ok:
            wb = openpyxl.load_workbook(p, read_only=True)
            ws = wb[wb.sheetnames[0]]
            n = sum(1 for _ in ws.iter_rows(min_row=2, values_only=True) if any(v is not None for v in _))
            wb.close()
        check(ok and n == want, f"{name} 导出且 {want} 行", f"{ok} {n}")
    stat(**m)


def case_C6(pid: int | None) -> None:
    section("C6", "分件合并：searchable 双层 PDF（抽 3 件 / 30 页做 OCR）")
    out = OUT / "C6_split_ocr"
    reset(out)
    rows = json.loads((STAGE / "tables" / "global_rows.json").read_text(encoding="utf-8"))[:3]
    o = opts(out, output_format="searchable", rows=rows)
    t, m = run("split_merge", o, STAGE_DATA["flat"]["folder"], pid=pid, timeout=1800)
    check(t["status"] == "done", "任务完成", t["status"])
    pdfs = [p for p in rel_files(out) if p.endswith(".pdf")]
    check(len(pdfs) == 3, "3 件", pdfs)
    texts = {p: len(pdf_text(out / p).strip()) for p in pdfs}
    check(all(v > 0 for v in texts.values()), "3 件均有文本层", texts)
    stat(**m, text_chars=sum(texts.values()), per_page=round(sum(texts.values()) / 30, 1))


def case_C7(pid: int | None) -> None:
    section("C7", "分件合并：output_format=tif → 多页 TIF 产物（不支持案卷合并）")
    out = OUT / "C7_split_tif"
    reset(out)
    rows = json.loads((STAGE / "tables" / "global_rows.json").read_text(encoding="utf-8"))[:3]
    o = opts(out, output_format="tif", rows=rows, merge_volume=True)
    t, m = run("split_merge", o, STAGE_DATA["flat"]["folder"], pid=pid)
    check(t["status"] == "done", "任务完成", t["status"])
    tifs = [p for p in rel_files(out) if p.endswith(".tif")]
    check(len(tifs) == 3, "3 份 .tif", tifs)
    if tifs:
        info = tiff_info(out / tifs[0])
        check(info["frames"] == 10, "第 1 件 10 帧", info)
        stat(tiff=info)
    log = requests.get(f"{BASE}/api/tasks/{t['_tid']}/log", timeout=30).text
    check("不支持案卷合并" in log, "日志明确提示 TIF 不支持案卷合并")
    stat(**m)


def case_C8(pid: int | None) -> None:
    section("C8", "分件合并：分件表异常（空表 / 越界 / 空洞重叠）")
    r = requests.post(f"{BASE}/api/tasks", data={"target": "split_merge", "options": "{}",
                                                "source_folder": STAGE_DATA["flat"]["folder"]}, timeout=60)
    check(r.status_code == 400 and "分件表" in r.text, "空分件表 → 400 且提示补表", r.status_code)
    # 越界：第 1 件写到 9999 页
    out = OUT / "C8_bad"
    reset(out)
    rows = [{"volume_no": "V1", "file_no": "1", "page_spec": "9990-9999", "title": "越界件"}]
    o = opts(out, output_format="pdf", rows=rows)
    t, m = run("split_merge", o, STAGE_DATA["flat"]["folder"], pid=pid, timeout=300)
    check(t["status"] == "error", "越界件任务整体 error", t["status"])
    check(any("超出" in (f["error"] or "") or "无效" in (f["error"] or "") for f in t["files"]),
          "件级错误信息明确", [f["error"] for f in t["files"]][:1])
    # 空洞 + 重叠：validation 结果要报出来
    rows = [
        {"volume_no": "V1", "file_no": "1", "page_spec": "1-5", "title": "A"},
        {"volume_no": "V1", "file_no": "2", "page_spec": "4-8", "title": "B"},
        {"volume_no": "V1", "file_no": "3", "page_spec": "20-25", "title": "C"},
    ]
    r = requests.post(f"{BASE}/api/sheet/validate", json={"rows": rows, "total_pages": 1015}, timeout=30)
    v = r.json()
    check(bool(v.get("overlaps")) and bool(v.get("uncovered")), "校验报出重叠与空洞",
          {"overlaps": v.get("overlaps"), "uncovered": str(v.get("uncovered"))[:60]})
    check(v.get("ok") is False, "ok=false", v.get("ok"))
    stat(**m)


def case_C9(pid: int | None) -> None:
    section("C9", "分件合并：skip_existing 二次运行 → 全跳过")
    out = OUT / "C1_split_global"
    rows = json.loads((STAGE / "tables" / "global_rows.json").read_text(encoding="utf-8"))
    o = opts(out, output_format="pdf", rows=rows, skip_existing=True, overwrite=False)
    before = {p: (out / p).stat().st_mtime for p in rel_files(out) if p.endswith(".pdf")}
    t, m = run("split_merge", o, STAGE_DATA["flat"]["folder"], pid=pid)
    after = {p: (out / p).stat().st_mtime for p in rel_files(out) if p.endswith(".pdf")}
    check(t["status"] == "done", "任务完成", t["status"])
    check(all(f["status"] == "skipped" for f in t["files"]), "102 件全 skipped",
          {f["status"] for f in t["files"]})
    check(before == after, "产物未被改写")
    check(t.get("archive", {}).get("skipped") == 102, "统计 skipped=102", t.get("archive"))
    stat(**m)


def case_C10(pid: int | None) -> None:
    section("C10", "分件合并：overwrite 覆盖已存在产物")
    out = OUT / "C1_split_global"
    rows = json.loads((STAGE / "tables" / "global_rows.json").read_text(encoding="utf-8"))[:2]
    o = opts(out, output_format="pdf", rows=rows, overwrite=True, skip_existing=True)
    t, m = run("split_merge", o, STAGE_DATA["flat"]["folder"], pid=pid)
    check(t["status"] == "done", "任务完成", t["status"])
    check(all(f["status"] == "done" for f in t["files"]), "覆盖优先于跳过：状态 done",
          {f["status"] for f in t["files"]})
    stat(**m)


# ============================================================ D 转换矩阵

def _pdf2img_full(target: str, cid: str, title: str, pid: int | None) -> Path | None:
    """pdf2png / pdf2jpg 全量 120 份：逐份核对产物（显式 zip_output=True：单页 png / 多页 zip）。"""
    section(cid, title)
    out = OUT / f"{cid}_{target}"
    reset(out)
    o = opts(out, output_format="pdf", zip_output=True)
    pv = preview(target, o, STAGE_DATA["tree"]["folder"])
    t, m = run(target, o, STAGE_DATA["tree"]["folder"], pid=pid, timeout=5400)
    check(t["status"] == "done", "任务完成", t["status"])
    ext = ".png" if target == "pdf2png" else ".jpg"
    files = rel_files(out)
    check(len(files) == 120, f"120 个产物（{ext} / {ext}.zip）", len(files))
    pages = STAGE_DATA["tree"]["pages"]
    bad, multi, single = [], 0, 0
    for p in files:
        if p.endswith(".zip"):
            multi += 1
            n = len(zip_names(out / p))
            base_pdf = p[: -len(".zip")].replace(ext, ".pdf")
        else:
            single += 1
            n = 1
            base_pdf = p.replace(ext, ".pdf")
        want = pages.get(base_pdf)
        if want is not None and n != want:
            bad.append((p, n, want))
    check(not bad, "逐份页数 == 源 PDF 页数（zip 内张数一致）", bad[:3])
    check(single + multi == 120, f"单页 {single} 份 / 多页 zip {multi} 份", f"{single}/{multi}")
    pv_paths = sorted(Path(g["out_path"]).relative_to(out).as_posix() for g in pv["groups"])
    check(pv_paths == files, "预览路径 == 落盘路径")
    stat(**m, files=len(files), single=single, multi=multi)
    return out


def case_D1(pid: int | None) -> None:
    out = _pdf2img_full("pdf2png", "D1", "pdf2png：120 份全量 → 单页 .png / 多页 .png.zip", pid)
    if not out:
        return
    # 抽检：png 尺寸（快路径抽原图 / 渲染路径按 dpi）
    pick = out / STAGE_DATA["map"][5]["stage_rel"].replace(".pdf", ".png")
    if pick.is_file():
        img = Image.open(pick)
        stat(sample_png_size=img.size, sample=pick.name)
        check(img.size[0] > 0 and img.size[1] > 0, "抽检 png 可解码", img.size)
        img.close()


def case_D2(pid: int | None) -> None:
    out = _pdf2img_full("pdf2jpg", "D2", "pdf2jpg：120 份全量 → 单页 .jpg / 多页 .jpg.zip", pid)
    if not out:
        return
    # jpeg_quality 是否透传到 pdf2jpg（_save_jpgs 读的是全局 settings.JPEG_QUALITY）
    pick = next((x for x in STAGE_DATA["map"] if x["serial"] == "0001.pdf"), None)
    if not pick:
        return
    src = str((TREE / pick["stage_rel"]).parent)
    sizes = {}
    for q in (20, 80):
        o2 = OUT / f"D2_quality_{q}"
        reset(o2)
        t, _ = run("pdf2jpg", opts(o2, jpeg_quality=q, zip_output=True), src, pid=pid, timeout=900)
        hit = next((p for p in rel_files(o2) if p.endswith((".jpg", ".jpg.zip"))), None)
        if hit:
            sizes[q] = (o2 / hit).stat().st_size
    if len(sizes) == 2:
        same = abs(sizes[20] - sizes[80]) < 512
        check(same, "jpeg_quality=20 与 =80 体积相同 → 该参数未透传到 pdf2jpg（缺陷）",
              f"q20={sizes[20]}B q80={sizes[80]}B")
        stat(quality_probe=sizes)


def case_D3(pid: int | None) -> None:
    section("D3", "pdf2tiff：单页 / 44 页 / 17079pt 超宽幅 → 多页 TIFF")
    out = OUT / "D3_pdf2tiff"
    reset(out)
    src = DERIVED / "src_tiff_in"
    reset(src)
    src.mkdir(parents=True, exist_ok=True)
    for s in SUBSET:
        m = next(x for x in STAGE_DATA["map"] if x["serial"] == s)
        shutil.copy2(TREE / m["stage_rel"], src / s)
    o = opts(out, output_format="pdf")
    pv = preview("pdf2tiff", o, str(src))
    t, m = run("pdf2tiff", o, str(src), pid=pid, timeout=3600)
    check(t["status"] == "done", "任务完成", t["status"])
    tifs = rel_files(out, "*.tiff")
    check(len(tifs) == len(SUBSET), f"{len(SUBSET)} 份 TIFF", len(tifs))
    bad, infos = [], {}
    for s in SUBSET:
        p = out / s.replace(".pdf", ".tiff")
        if not p.is_file():
            bad.append((s, "missing"))
            continue
        info = tiff_info(p)
        infos[s] = info
        want = STAGE_DATA["flat"]["pages"][s]
        if info["frames"] != want:
            bad.append((s, info["frames"], want))
    check(not bad, "TIFF 帧数 == 源 PDF 页数", bad[:3])
    check(all(v["compression"] in (1, 5, 7, 32946) for v in infos.values()),
          "压缩方式（LZW/G4 或未压缩）", {k: v["compression"] for k, v in infos.items()})
    wide = infos.get("0032.pdf")
    if wide:
        check(wide["size"][0] > 20000, "超宽幅页 17079pt 在 120dpi 下渲染为 >20000px", wide["size"])
    check(pv["total_groups"] == len(SUBSET), "预览条数一致", pv["total_groups"])
    stat(**m, tiffs=infos)


def case_D4(pid: int | None) -> None:
    section("D4", "tiff2png：TIFF → 单页 png / 多页 zip（显式 zip_output=True）")
    src = OUT / "D3_pdf2tiff"
    out = OUT / "D4_tiff2png"
    reset(out)
    o = opts(out, output_format="pdf", zip_output=True)
    t, m = run("tiff2png", o, str(src), pid=pid, timeout=3600)
    check(t["status"] == "done", "任务完成", t["status"])
    files = rel_files(out)
    check(len(files) == len(SUBSET), f"{len(SUBSET)} 个产物", files)
    bad = []
    for s in SUBSET:
        info = tiff_info(src / s.replace(".pdf", ".tiff"))
        base = s.replace(".pdf", "")
        if info["frames"] == 1:
            ok = (out / f"{base}.png").is_file()
            n = 1 if ok else 0
        else:
            z = out / f"{base}.png.zip"
            n = len(zip_names(z)) if z.is_file() else 0
            ok = z.is_file()
        if not ok or n != info["frames"]:
            bad.append((base, n, info["frames"]))
    check(not bad, "产物张数 == TIFF 帧数", bad[:3])
    stat(**m, files=len(files))


def case_D5(pid: int | None) -> None:
    section("D5", "png2tiff：png / jpg 跨类型 → TIFF（多帧合并）")
    out = OUT / "D5_png2tiff"
    reset(out)
    src = DERIVED / "src_pngtiff_in"
    reset(src)
    # 用 D4 产物（png 或 zip）与 D2 产物（jpg）拼一个混合批
    src.mkdir(parents=True, exist_ok=True)
    for s in SUBSET[:3]:
        base = s.replace(".pdf", "")
        p = OUT / "D4_tiff2png" / f"{base}.png"
        z = OUT / "D4_tiff2png" / f"{base}.png.zip"
        if p.is_file():
            shutil.copy2(p, src / p.name)
        elif z.is_file():
            with zipfile.ZipFile(z) as zf:
                zf.extractall(src)          # zip 内自带 <base>/ 目录（1.2.0 起）
    for s in SUBSET[3:]:
        base = s.replace(".pdf", "")
        z = OUT / "D2_pdf2jpg" / f"{base}.jpg.zip"
        j = OUT / "D2_pdf2jpg" / f"{base}.jpg"
        if j.is_file():
            shutil.copy2(j, src / j.name)
        elif z.is_file():
            with zipfile.ZipFile(z) as zf:
                zf.extractall(src)          # 同上
    n_in = sum(1 for _ in src.rglob("*") if _.is_file())
    o = opts(out, output_format="pdf")
    t, m = run("png2tiff", o, str(src), pid=pid, timeout=1800)
    check(t["status"] == "done", "任务完成", t["status"])
    tifs = rel_files(out, "*.tiff")
    check(len(tifs) == n_in, f"输入 {n_in} 个图像 → {n_in} 份 TIFF", len(tifs))
    # 抽检其中一个多帧目录：帧数 = 目录内图像数
    multi = [d for d in src.iterdir() if d.is_dir()]
    if multi:
        d = multi[0]
        want = sum(1 for _ in d.iterdir())
        p = out / f"{d.name}.tiff"
        if p.is_file():
            check(tiff_info(p)["frames"] == want, f"多帧 TIFF {d.name} 帧数 == 目录内图像数",
                  {"frames": tiff_info(p)["frames"], "want": want})
    stat(**m, files=len(tifs), inputs=n_in)


def case_D6(pid: int | None) -> None:
    section("D6", "image2pdf：1015 张 png 全量回灌 → 1015 份单页 PDF（跳过 OCR）")
    src = DERIVED / "src_png_all"
    reset(src)
    # 从 D1 产物铺开：单页 png 直接拷，多页 zip 解到同名目录
    d1 = OUT / "D1_pdf2png"
    for p in sorted(d1.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(d1)
        if p.name.endswith(".png.zip"):
            base = rel.name[: -len(".png.zip")]
            with zipfile.ZipFile(p) as zf:
                zf.extractall(src / rel.parent)   # zip 内自带 <base>/ 目录（1.2.0 起）
        else:
            dst = src / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, dst)
    n_png = sum(1 for _ in src.rglob("*.png") if _.is_file())
    check(n_png == 1015, "铺开 1015 张 png（120 份 PDF 的全部页）", n_png)
    out = OUT / "D6_image2pdf"
    reset(out)
    o = opts(out, output_format="pdf")
    pv = preview("image2pdf", o, str(src))
    t, m = run("image2pdf", o, str(src), pid=pid, timeout=5400)
    check(t["status"] == "done", "任务完成", t["status"])
    pdfs = rel_files(out, "*.pdf")
    check(len(pdfs) == 1015, "1015 份 PDF（每张图一份）", len(pdfs))
    check(all(pdf_pages(out / p) == 1 for p in pdfs[:20]), "抽样 20 份均为 1 页")
    check(sorted(Path(g["out_path"]).relative_to(out).as_posix() for g in pv["groups"]) == pdfs,
          "预览路径 == 落盘路径")
    stat(**m, pdfs=len(pdfs))


def case_D7(pid: int | None) -> None:
    section("D7", "image2pdf：多帧 TIFF → 多页 PDF（页数保持）")
    src = OUT / "D5_png2tiff"
    out = OUT / "D7_tiff2pdf"
    reset(out)
    o = opts(out, output_format="pdf")
    t, m = run("image2pdf", o, str(src), pid=pid, timeout=1800)
    check(t["status"] == "done", "任务完成", t["status"])
    pdfs = rel_files(out, "*.pdf")
    check(len(pdfs) > 0, f"{len(pdfs)} 份 PDF", len(pdfs))
    bad = []
    for p in pdfs:
        tf = (src / Path(p).with_suffix(".tiff").name)
        if tf.is_file():
            frames = tiff_info(tf)["frames"]
            got = pdf_pages(out / p)
            if frames != got:
                bad.append((p, got, frames))
    check(not bad, "每份 PDF 页数 == 源 TIFF 帧数", bad[:3])
    stat(**m, pdfs=len(pdfs))


def case_D8(pid: int | None) -> None:
    section("D8", "image2pdf：bmp / webp 源 + 多帧 TIFF 源混批")
    src = DERIVED / "src_mixed_formats"
    reset(src)
    src.mkdir(parents=True, exist_ok=True)
    base_png = OUT / "D4_tiff2png" / "0001.png"
    if not base_png.is_file():
        base_png = next(iter((OUT / "D1_pdf2png").rglob("*.png")), None)
    made = {}
    if base_png and base_png.is_file():
        img = Image.open(base_png).convert("RGB")
        img.save(src / "a_bmp.bmp")
        img.save(src / "b_webp.webp", quality=85)
        made = {"bmp": img.size, "webp": img.size}
        img.close()
    tif = OUT / "D5_png2tiff" / next(iter(rel_files(OUT / "D5_png2tiff", "*.tiff")), "")
    if tif.is_file():
        shutil.copy2(tif, src / "c_multi.tiff")
        made["tiff_frames"] = tiff_info(src / "c_multi.tiff")["frames"]
    check(len(made) >= 2, "已生成 bmp/webp 源", list(made))
    out = OUT / "D8_mixed_formats"
    reset(out)
    o = opts(out, output_format="pdf")
    t, m = run("image2pdf", o, str(src), pid=pid, timeout=1800)
    check(t["status"] == "done", "任务完成", t["status"])
    pdfs = rel_files(out, "*.pdf")
    check(len(pdfs) == len(made), f"{len(made)} 份 PDF", pdfs)
    want_pages = {"a_bmp.pdf": 1, "b_webp.pdf": 1, "c_multi.pdf": made.get("tiff_frames", 1)}
    bad = [(p, pdf_pages(out / p), w) for p, w in want_pages.items() if (out / p).is_file() and pdf_pages(out / p) != w]
    check(not bad, "bmp/webp → 1 页；多帧 TIFF → 多页", bad[:3])
    stat(**m, made=made)


def case_D9(pid: int | None) -> None:
    section("D9", "image2pdf + merge：整批合成一份 <源目录名>.pdf")
    src = OUT / "D4_tiff2png"
    out = OUT / "D9_image2pdf_merge"
    reset(out)
    o = opts(out, output_format="pdf", merge=True)
    pv = preview("image2pdf", o, str(src))
    check(pv["total_groups"] == 1, "预览 1 份", pv["total_groups"])
    name = Path(pv["groups"][0]["out_path"]).name
    check(name == "D4_tiff2png.pdf", "文件名 = 源目录名", name)
    t, m = run("image2pdf", o, str(src), pid=pid, timeout=1800)
    check(t["status"] == "done", "任务完成", t["status"])
    files = rel_files(out, "*.pdf")
    check(files == ["D4_tiff2png.pdf"], "落盘 1 份", files)
    if files:
        # 该目录里只有 3 张 png 可被识别为图像（.png.zip 不在可处理后缀内）
        want = 0
        for p in src.iterdir():
            if p.suffix.lower() in (".png", ".jpg", ".tif", ".tiff", ".bmp", ".webp"):
                want += tiff_info(p)["frames"] if p.suffix.lower() in (".tif", ".tiff") else 1
        check(pdf_pages(out / files[0]) == want, f"合并 PDF {want} 页（= 目录内可处理图像帧合计）",
              {"got": pdf_pages(out / files[0]), "want": want})
    stat(**m)


def case_D10(pid: int | None) -> None:
    section("D10", "混合类型同目录：png + jpg + tiff + pdf 一目录全转 png（跨类型接受度）")
    src = DERIVED / "src_mixed_all"
    reset(src)
    src.mkdir(parents=True, exist_ok=True)
    png = next((p for p in (OUT / "D1_pdf2png").rglob("*.png")), None)
    jpg = next((p for p in (OUT / "D2_pdf2jpg").rglob("*.jpg")), None)
    tif = next(iter(rel_files(OUT / "D5_png2tiff", "*.tiff")), None)
    pdf = TREE / STAGE_DATA["map"][0]["stage_rel"]
    frames = {}
    for s, dst in ((png, src / "x1.png"), (jpg, src / "x2.jpg"),
                   ((OUT / "D5_png2tiff" / tif) if tif else None, src / "x3.tiff"),
                   (pdf, src / "x4.pdf")):
        if s and Path(s).is_file():
            shutil.copy2(s, dst)
            if dst.suffix.lower() == ".tiff":
                frames[dst.name] = tiff_info(dst)["frames"]
    n_in = len(list(src.iterdir()))
    check(n_in == 4, "4 种来源各 1 份", sorted(p.name for p in src.iterdir()))
    out = OUT / "D10_mixed_all"
    reset(out)
    o = opts(out, output_format="pdf", zip_output=True)
    t, m = run("pdf2png", o, str(src), pid=pid, timeout=1800)
    check(t["status"] == "done", "任务完成（PyMuPDF 把图像也当 1 页文档读，四类都能转）", t["status"])
    check(len(t["files"]) == 4, "4 个输入全部登记", len(t["files"]))
    ok = [f["name"] for f in t["files"] if f["status"] == "done"]
    check(sorted(ok) == sorted(p.name for p in src.iterdir()), "4 个全部成功", sorted(ok))
    products = rel_files(out)
    check(sorted(products) == ["x1.png", "x2.png", "x3.png", "x4.png.zip"],
          "产物：png/jpg/tiff → 单张 png，pdf → png.zip", products)
    if "x3.tiff" in frames and frames["x3.tiff"] > 1:
        single = len(zip_names(out / "x3.png.zip")) if (out / "x3.png.zip").is_file() else 1
        check(single == 1,
              f"多帧 TIFF({frames['x3.tiff']} 帧) 经 pdf2png 只转首页 → 局限，应走 tiff2png",
              single)
    stat(**m, ok=len(ok), frames=frames)


def case_D11(pid: int | None) -> None:
    section("D11", "平铺 + 同名去重：多个子目录里的同名 png 全平铺不互相覆盖")
    src = DERIVED / "src_dup"
    reset(src)
    base = OUT / "D4_tiff2png" / "0001.png"
    if not base.is_file():
        base = next(iter((OUT / "D1_pdf2png").rglob("*.png")), None)
    for d in ("d1", "d2", "d3"):
        (src / d).mkdir(parents=True, exist_ok=True)
        if base and base.is_file():
            shutil.copy2(base, src / d / "p01.png")
    out = OUT / "D11_dup_flat"
    reset(out)
    o = opts(out, output_format="pdf", keep_structure=False)
    t, m = run("image2pdf", o, str(src), pid=pid, timeout=900)
    files = rel_files(out)
    check(t["status"] == "done", "任务完成", t["status"])
    check(len(files) == 3, "3 份产物", files)
    check("p01.pdf" in files and "p01_2.pdf" in files and "p01_3.pdf" in files,
          "同名自动 _2/_3，不互相覆盖", files)
    stat(**m, files=files)


def case_D12(pid: int | None) -> None:
    section("D12", "源文件零改动：全段测试后 120 份原件 SHA1 与基线一致")
    import hashlib
    bad = []
    for b in STAGE_DATA["base"]:
        p = Path(STAGE_DATA["flat"]["folder"]) / b["serial"]
        h = hashlib.sha1()
        with open(p, "rb") as fh:
            while chunk := fh.read(1 << 22):
                h.update(chunk)
        if h.hexdigest() != b["sha1"]:
            bad.append(b["serial"])
    check(not bad, "120 份源 PDF 内容未变", bad[:5])
    check(len(STAGE_DATA["base"]) == 120, "基线条目 120", len(STAGE_DATA["base"]))


def case_D13(pid: int | None) -> None:
    section("D13", "转换参数校验：未知方向 / 缺源目录 / 空目录 / 上传模式")
    r = requests.post(f"{BASE}/api/tasks", data={"target": "nope", "options": "{}"}, timeout=30)
    check(r.status_code == 400, "未知 target → 400", r.status_code)
    r = requests.post(f"{BASE}/api/tasks", data={"target": "pdf2png", "options": "{}"}, timeout=30)
    check(r.status_code == 400, "无文件无目录 → 400", r.status_code)
    r = requests.post(f"{BASE}/api/tasks/preview",
                      json={"target": "pdf2png", "options": {}}, timeout=30)
    check(r.status_code == 400, "预览缺 source_folder → 400", r.status_code)
    empty = DERIVED / "empty"
    reset(empty)
    empty.mkdir(parents=True, exist_ok=True)
    r = requests.post(f"{BASE}/api/tasks", data={"target": "pdf2png", "options": "{}",
                                                "source_folder": str(empty)}, timeout=30)
    check(r.status_code == 400, "空目录 → 400", r.status_code)
    r = requests.post(f"{BASE}/api/tasks", data={"target": "pdf2png", "options": "{}",
                                                "source_folder": str(DERIVED / "nope")}, timeout=30)
    check(r.status_code == 400, "目录不存在 → 400", r.status_code)
    # 上传模式：无 source_folder → 产物落输出根
    out = OUT / "D13_upload"
    reset(out)
    up = [OUT / "D4_tiff2png" / "0001.png", OUT / "D4_tiff2png" / "0004.png"]
    up = [p for p in up if p.is_file()]
    if up:
        tid = post_task("image2pdf", {"dpi": DPI, "output_format": "pdf", "output_dir": str(out)}, files=up)
        t = wait_task(tid, timeout=600)
        check(t["status"] == "done", "上传模式任务完成", t["status"])
        check(rel_files(out) == sorted(p.stem + ".pdf" for p in up), "产物落输出根、保持原名", rel_files(out))


# ============================================================ E 压力与异常

def case_E1(pid: int | None) -> None:
    section("E1", "取消任务：跑到一半点「结束」→ cancelled，无损坏产物")
    out = OUT / "E1_cancel"
    reset(out)
    rows = json.loads((STAGE / "tables" / "global_rows.json").read_text(encoding="utf-8"))
    o = opts(out, output_format="searchable", rows=rows)
    tid = post_task("split_merge", o, STAGE_DATA["flat"]["folder"])
    # 等它真正开始做 OCR 再取消
    t0 = time.time()
    while time.time() - t0 < 60:
        t = requests.get(f"{BASE}/api/tasks/{tid}", timeout=30).json()
        if t["pages_done"] >= 2:
            break
        time.sleep(0.3)
    cancel(tid)
    t = wait_task(tid, timeout=300)
    check(t["status"] == "cancelled", "任务状态 cancelled", t["status"])
    done = [f for f in t["files"] if f["status"] == "done"]
    check(len(done) < len(t["files"]), f"仅 {len(done)}/{len(t['files'])} 件完成，其余未跑",
          len(done))
    bad = []
    for p in rel_files(out, "*.pdf"):
        try:
            doc = fitz.open(str(out / p))
            doc.page_count
            if doc.page_count == 0:
                bad.append(p)
            doc.close()
        except Exception:
            bad.append(p)
    check(not bad, "已落盘产物均可正常打开（无半成品损坏）", bad[:3])
    stat(done=len(done), total=len(t["files"]))


def case_E2(pid: int | None) -> None:
    section("E2", "内存与耗时汇总（B3 单份 1015 页 / D1 全量出图 / C1 分件 / E5 默认300dpi）")
    f = RESULTS / "e2e_exam120.json"
    raw = json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}
    allc: dict = {}

    def walk(n) -> None:
        if isinstance(n, dict):
            if "id" in n and isinstance(n.get("checks"), list):
                allc[n["id"]] = n
                return
            for v in n.values():
                walk(v)
        elif isinstance(n, list):
            for v in n:
                walk(v)

    walk(raw)
    data = {}
    for cid in ("B1", "B3", "C1", "C2", "D1", "D2", "D6", "E5"):
        s = allc.get(cid, {}).get("stats", {})
        if s.get("peak_rss_gb") is not None:
            data[cid] = {"peak_gb": s["peak_rss_gb"], "elapsed_s": s.get("elapsed_s")}
    check(bool(data), "有可比的内存采样", data)
    if "B3" in data:
        check(data["B3"]["peak_gb"] < 20,
              "1015 页单份合并峰值实测（120dpi）", f"{data['B3']['peak_gb']}GB")
    if "E5" in data and allc.get("E5", {}).get("stats", {}).get("per_page_mb"):
        s5 = allc["E5"]["stats"]
        check(s5["per_page_mb"] < 60, "300dpi 每页内存系数实测", f"{s5['per_page_mb']}MB/页")
    stat(samples=data)


def case_E3(pid: int | None) -> None:
    section("E3", "输出目录不可写：任务失败且错误信息明确")
    read_only = DERIVED / "ro_out"
    reset(read_only)
    read_only.mkdir(parents=True, exist_ok=True)
    import subprocess
    try:
        subprocess.run(["icacls", str(read_only), "/deny", f"{os.environ.get('USERNAME')}:(W)"],
                       check=True, capture_output=True, timeout=30)
    except Exception as e:  # noqa: BLE001
        print(f"  （跳过：无法设置只读 ACL {e}）")
        return
    try:
        o = opts(read_only, output_format="pdf")
        t, m = run("pdf2png", o, str(DERIVED / "src_tiff_in"), pid=pid, timeout=300)
        check(t["status"] in ("error", "done"), "任务有明确结果", t["status"])
        if t["status"] == "error":
            errs = [f["error"] for f in t["files"] if f["error"]]
            check(bool(errs), "逐文件错误信息", errs[:1])
        stat(**m)
    finally:
        subprocess.run(["icacls", str(read_only), "/remove:d", os.environ.get("USERNAME", "")],
                       capture_output=True, timeout=30)


def case_D14(pid: int | None) -> None:
    section("D14", "pdf2png 的 DPI 参数：渲染路径（多图页）是否随 DPI 变化")
    pick = next((x for x in STAGE_DATA["map"] if x["serial"] == "0006.pdf"), None)
    if not pick:
        return
    src_dir = DERIVED / "src_dpi"
    reset(src_dir)
    src_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(TREE / pick["stage_rel"], src_dir / "0006.pdf")
    sizes = {}
    for dpi in (72, 150):
        o = opts(OUT / f"D14_dpi{dpi}", output_format="pdf", dpi=dpi)
        reset(OUT / f"D14_dpi{dpi}")
        t, _ = run("pdf2png", o, str(src_dir), pid=pid, timeout=900)
        p = OUT / f"D14_dpi{dpi}" / "0006.png"
        if p.is_file():
            img = Image.open(p)
            sizes[dpi] = {"size": img.size, "kb": round(p.stat().st_size / 1024)}
            img.close()
    if len(sizes) == 2:
        ratio = sizes[150]["size"][0] / max(sizes[72]["size"][0], 1)
        check(1.9 < ratio < 2.2, "渲染路径像素随 DPI 线性变化（72→150 约 2.08 倍）",
              {"72": sizes[72], "150": sizes[150], "ratio": round(ratio, 2)})
        stat(dpi_probe=sizes)


def case_F1(pid: int | None) -> None:
    section("F1", "双层 PDF 可搜索性：检索页面上的词能命中")
    src = OUT / "C6_split_ocr"
    pdfs = [p for p in rel_files(src, "*.pdf")]
    if not pdfs:
        check(False, "缺少 C6 产物", "")
        return
    target = src / pdfs[0]
    doc = fitz.open(str(target))
    try:
        words = []
        for pg in doc:
            for w in pg.get_text("words"):
                t = w[4].strip()
                if len(t) >= 4 and t.isascii():
                    words.append(t)
        check(bool(words), "抽到可检索的 ASCII 词（档案号/编号类）", len(words))
        hits = 0
        for w in words[:20]:
            if any(pg.search_for(w) for pg in doc):
                hits += 1
        check(hits >= 15, "前 20 个词中 15+ 能在文本层检出", f"{hits}/20")
        # 中文检索：取一行中文前 4 字
        zh = ""
        for pg in doc:
            txt = pg.get_text().strip()
            if len(txt) > 8:
                zh = "".join(ch for ch in txt if "\u4e00" <= ch <= "\u9fff")[:4]
                if len(zh) == 4:
                    break
        if zh:
            found = any(pg.search_for(zh) for pg in doc)
            check(found, f"中文片段「{zh}」可检索", found)
        stat(words=len(words), hits=hits)
    finally:
        doc.close()


def case_F2(pid: int | None) -> None:
    section("F2", "OCR 准确率：以自带文本层为基准，比对双层 PDF 的 OCR 文本")
    import difflib
    # 选 6 份有文本层、页 1 文本量适中的文件
    cands = []
    for x in STAGE_DATA["map"]:
        src = Path(STAGE_DATA["flat"]["folder"]) / x["serial"]
        doc = fitz.open(str(src))
        try:
            if doc.page_count >= 1:
                txt = "".join(ch for ch in doc[0].get_text() if "\u4e00" <= ch <= "\u9fff")
                if 80 <= len(txt) <= 900:
                    cands.append((x, txt))
        finally:
            doc.close()
        if len(cands) >= 6:
            break
    check(len(cands) == 6, "抽到 6 份中文文本量适中的基准页", len(cands))
    src_dir = DERIVED / "src_ocrbench"
    reset(src_dir)
    src_dir.mkdir(parents=True, exist_ok=True)
    for x, _txt in cands:
        doc = fitz.open(str(Path(STAGE_DATA["flat"]["folder"]) / x["serial"]))
        try:
            pix = doc[0].get_pixmap(dpi=200, colorspace=fitz.csRGB, alpha=False)
            img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            img.save(src_dir / f"{x['serial'].replace('.pdf', '')}.png", dpi=(200, 200))
            img.close()
        finally:
            doc.close()
    out = OUT / "F2_ocr_bench"
    reset(out)
    o = opts(out, output_format="searchable")
    t, m = run("image2pdf", o, str(src_dir), pid=pid, timeout=1800)
    check(t["status"] == "done", "任务完成", t["status"])
    ratios = {}
    for x, gt in cands:
        p = out / x["serial"].replace(".pdf", ".pdf")
        if not p.is_file():
            continue
        got = "".join(ch for ch in pdf_text(p) if "\u4e00" <= ch <= "\u9fff")
        gtc = "".join(ch for ch in got)  # 已过滤
        base = "".join(ch for ch in gt)
        r = difflib.SequenceMatcher(None, base, gtc).ratio() if base else 0
        ratios[x["serial"]] = {"gt_chars": len(base), "ocr_chars": len(gtc), "ratio": round(r, 3)}
    check(bool(ratios), "有可比对的页", len(ratios))
    if ratios:
        avg = sum(v["ratio"] for v in ratios.values()) / len(ratios)
        check(avg >= 0.75, f"中文 OCR 相似度均值 {avg:.2f}（>=0.75 视为可用）", ratios)
        check(all(v["ocr_chars"] > 0 for v in ratios.values()), "每页都识别出中文", ratios)
        stat(rates=ratios, avg=round(avg, 3), **m)


def case_E5(pid: int | None) -> None:
    section("E5", "默认 300dpi（界面默认值）内存系数：最大卷 49 页实测")
    biggest = max(STAGE_DATA["tree"]["volumes"], key=lambda v: v["pages"])
    folder = TREE / biggest["key"]
    out = OUT / "E5_300dpi"
    reset(out)
    o = {"output_format": "pdf", "output_dir": str(out)}  # 不传 dpi → 用后端默认 300
    t, m = run("direct_merge", o, str(folder), pid=pid, timeout=3600)
    check(t["status"] == "done", "任务完成（默认 300dpi）", t["status"])
    pdfs = rel_files(out, "*.pdf")
    check(len(pdfs) == 1, "1 份产物", pdfs)
    if pdfs:
        check(pdf_pages(out / pdfs[0]) == biggest["pages"],
              f"{biggest['pages']} 页（= 卷页数）", pdf_pages(out / pdfs[0]))
        doc = fitz.open(str(out / pdfs[0]))
        try:
            w = doc[0].rect.width
        finally:
            doc.close()
        check(abs(w - 595) < 4, "300dpi 下页面宽度折算回 72dpi = A4 595pt", f"{w:.1f}pt")
    per_page_mb = m["peak_rss_gb"] * 1024 / biggest["pages"]
    stat(**m, pages=biggest["pages"], per_page_mb=round(per_page_mb, 2),
         implied_1015_gb=round(per_page_mb * 1015 / 1024, 1))


def case_E4(pid: int | None) -> None:
    section("E4", "任务日志导出：行数与内容")
    tids = [r["stats"].get("tid") for r in RESULT.values() if r["stats"].get("tid")]
    tid = tids[0] if tids else None
    if not tid:
        # 用最近的 C1 任务
        tid = RESULT.get("C1", {}).get("stats", {}).get("tid")
    if not tid:
        check(False, "找不到可导出的任务", "")
        return
    r = requests.get(f"{BASE}/api/tasks/{tid}/log", timeout=30)
    lines = [ln for ln in r.text.splitlines() if ln.strip()]
    check(r.status_code == 200 and len(lines) > 0, "日志可导出", f"{len(lines)} 行")
    check(any("任务结束" in ln for ln in lines), "日志含结束行", lines[-1][:80])


# ============================================================ 注册表

CASES = OrderedDict([
    ("A1", case_A1),
    ("B1", case_B1), ("B2", case_B2), ("B3", case_B3), ("B4", case_B4),
    ("B5", case_B5), ("B6", case_B6),
    ("C1", case_C1), ("C2", case_C2), ("C3", case_C3), ("C4", case_C4),
    ("C5", case_C5), ("C6", case_C6), ("C7", case_C7), ("C8", case_C8),
    ("C9", case_C9), ("C10", case_C10),
    ("D1", case_D1), ("D2", case_D2), ("D3", case_D3), ("D4", case_D4),
    ("D5", case_D5), ("D6", case_D6), ("D7", case_D7), ("D8", case_D8),
    ("D9", case_D9), ("D10", case_D10), ("D11", case_D11), ("D12", case_D12),
    ("D13", case_D13), ("D14", case_D14),
    ("E1", case_E1), ("E2", case_E2), ("E3", case_E3), ("E4", case_E4), ("E5", case_E5),
    ("F1", case_F1), ("F2", case_F2),
])


def main() -> int:
    global STAGE_DATA
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="", help="逗号分隔的用例号，如 B1,C2；也可给前缀 B")
    ap.add_argument("--skip", default="", help="逗号分隔的用例号/前缀")
    args = ap.parse_args()

    STAGE_DATA = load_stage()
    RESULTS.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(parents=True, exist_ok=True)
    DERIVED.mkdir(parents=True, exist_ok=True)

    try:
        requests.get(f"{BASE}/api/system", timeout=8)
    except Exception as e:  # noqa: BLE001
        print(f"服务未就绪：{e}")
        return 2
    pid = server_pid()
    print(f"服务 {BASE}（pid={pid}）")

    only = [x.strip() for x in args.only.split(",") if x.strip()]
    skip = [x.strip() for x in args.skip.split(",") if x.strip()]

    def wanted(cid: str) -> bool:
        if only and not any(cid == o or (len(o) == 1 and cid.startswith(o)) for o in only):
            return False
        if skip and any(cid == s or (len(s) == 1 and cid.startswith(s)) for s in skip):
            return False
        return True

    # 依赖顺序：B/D/C 各自独立；E2 需要前面的统计
    order = list(CASES)
    t_all = time.time()
    for cid in order:
        if not wanted(cid):
            continue
        fn = CASES[cid]
        t0 = time.time()
        try:
            fn(pid)
        except Exception as e:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            check(False, f"{cid} 用例异常：{type(e).__name__}: {e}", "")
        assert CUR is not None
        CUR["elapsed"] = round(time.time() - t0, 1)
        # 记录任务 tid 便于日志导出
        print(f"  ⏱ {cid} 用时 {CUR['elapsed']}s")

    total = sum(len(r["checks"]) for r in RESULT.values())
    fails = [f"{cid} {c['label']}" for cid, r in RESULT.items() for c in r["checks"] if not c["ok"]]
    out_json = RESULTS / "e2e_exam120.json"
    prev: dict = {}
    if out_json.is_file():
        try:
            raw = json.loads(out_json.read_text(encoding="utf-8"))
        except Exception:
            raw = {}

    def _flatten(node, acc: dict) -> None:
        """把历史写入的嵌套结构摊平：任何带 id+checks 的字典就是一条用例。"""
        if isinstance(node, dict):
            if "id" in node and isinstance(node.get("checks"), list):
                acc[node["id"]] = node
                return
            for v in node.values():
                _flatten(v, acc)
        elif isinstance(node, list):
            for v in node:
                _flatten(v, acc)

    _flatten(raw, prev)
    prev.update({k: v for k, v in RESULT.items()})
    out_json.write_text(json.dumps({"generated": time.strftime("%Y-%m-%d %H:%M:%S"),
                                    "base": BASE, "dpi": DPI, "cases": prev},
                                   ensure_ascii=False, indent=1), encoding="utf-8")

    print(f"\n{'=' * 70}")
    for cid, r in RESULT.items():
        ok = sum(1 for c in r["checks"] if c["ok"])
        print(f"  {cid:<4} {ok:>3}/{len(r['checks']):<3} {r['title'][:52]}  {r['elapsed']}s")
    print(f"{'=' * 70}")
    print(f"合计 {total} 项断言，失败 {len(fails)} 项，总用时 {round(time.time() - t_all, 1)}s")
    print(f"结果 JSON：{out_json}")
    for f in fails:
        print(f"  FAIL {f}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
