# -*- coding: utf-8 -*-
"""旋转（90/270/180）专项回归：双层 PDF 自动转正 + 快路径尊重 /Rotate。

覆盖 12 条用例：
  R1  EXIF Orientation=6  → 转正、页面竖、文字顺序对
  R2  EXIF Orientation=8  → 同上
  R3  TIFF Orientation=6  → 同上
  R4  PNG 像素逆时针 90°  → 自动判向转正
  R5  PNG 像素顺时针 90°  → 自动判向转正（与 R4 互为镜像，防"只认一个方向"）
  R6  PDF /Rotate 90      → 页面按显示转正（渲染路径）
  R7  PDF /Rotate 270     → 同上
  R8  pdf2png 快路径 + /Rotate 90 → 产物方向 == 页面显示方向
  R9  pdf2png 快路径 + /Rotate 0  → 与原图一致（对照组）
  R10 auto_rotate=false   → 保持旧行为（侧躺仍是侧躺）
  R11 rotate_deg=180 人工兜底 → 180° 内容被转正
  R12 不误转：超宽幅图纸 / 正常 A4 保持原方向

用法（服务需先启动，默认 8016）：
    cd backend
    .venv\\Scripts\\python.exe scripts\\e2e_rotate.py
"""
from __future__ import annotations

import difflib
import io
import json
import os
import shutil
import time
from collections import Counter
from pathlib import Path

import numpy as np
import pymupdf as fitz
import requests
from PIL import Image

BASE = (os.environ.get("OV_BASE") or "http://127.0.0.1:8016").rstrip("/")
BACKEND = Path(__file__).resolve().parent.parent
WORK = BACKEND / "data" / "rot_regress"
EXAM = Path(r"D:\projects\ov-archive\测试数据\集成考卷_衢宁120")
SRC_TEXT = EXAM / "0016.pdf"      # 1 张内嵌图 + 文本层，A4
SRC_WIDE = EXAM / "0032.pdf"      # 17079pt 超宽幅图纸
SRC_NORMAL = EXAM / "0002.pdf"    # 普通 A4 竖版
DPI = 120

CHECKS = 0
FAILS: list[str] = []


def check(ok: bool, label: str, detail: object = "") -> bool:
    global CHECKS
    CHECKS += 1
    if ok:
        print(f"  ok   {label}")
    else:
        FAILS.append(label)
        print(f"  FAIL {label}" + (f"   →  {detail}" if detail != "" else ""))
    return ok


def section(title: str) -> None:
    print(f"\n== {title} ==")


def zh(t: str) -> str:
    return "".join(ch for ch in t if "\u4e00" <= ch <= "\u9fff")


def bag(a: str, b: str) -> float:
    ca, cb = Counter(a), Counter(b)
    if not ca:
        return 0.0
    return sum(min(ca[k], cb[k]) for k in ca) / len(a)


def gt_of(pdf: Path) -> str:
    d = fitz.open(str(pdf))
    try:
        return zh(d[0].get_text())
    finally:
        d.close()


def ref_img(pdf: Path) -> Image.Image:
    d = fitz.open(str(pdf))
    try:
        px = d[0].get_pixmap(dpi=DPI, colorspace=fitz.csRGB, alpha=False)
        return Image.frombytes("RGB", (px.width, px.height), px.samples)
    finally:
        d.close()


# ---------------------------------------------------------------- 任务

def run(target: str, folder: Path, options: dict) -> dict:
    out = folder / "out"
    shutil.rmtree(out, ignore_errors=True)
    o = {"dpi": DPI, "jpeg_quality": 80, "keep_structure": True,
         "output_dir": str(out), **options}
    r = requests.post(f"{BASE}/api/tasks",
                      data={"target": target, "source_folder": str(folder),
                            "recursive": "true", "options": json.dumps(o, ensure_ascii=False)},
                      timeout=120)
    if r.status_code != 200:
        raise RuntimeError(f"{target} 建任务失败 {r.status_code}: {r.text[:200]}")
    tid = r.json()["task_id"]
    t0 = time.time()
    while time.time() - t0 < 900:
        s = requests.get(f"{BASE}/api/tasks/{tid}", timeout=30).json()
        if s["status"] in ("done", "error", "cancelled"):
            return s
        time.sleep(0.3)
    raise TimeoutError(tid)


def case_dir(name: str) -> Path:
    d = WORK / name
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True, exist_ok=True)
    return d


def open_product_image(path: Path) -> Image.Image:
    """产物可能是单张 png，也可能是多页 zip；取第 1 张。"""
    if path.suffix.lower() == ".zip":
        import zipfile
        with zipfile.ZipFile(path) as zf:
            name = sorted(zf.namelist())[0]
            return Image.open(io.BytesIO(zf.read(name)))
    return Image.open(path)


def product_page(s: dict, folder: Path) -> tuple[Path, fitz.Page | None]:
    pdfs = sorted((folder / "out").rglob("*.pdf"))
    if not pdfs:
        raise RuntimeError(f"没有产物：{s.get('status')} {[f.get('error') for f in s.get('files', [])]}")
    return pdfs[0], None


def ink_hit(pdf: Path, dpi: int = DPI) -> tuple[int, int, float]:
    """文本层是否压在真实字形上：逐个词框看框内有没有墨迹。"""
    d = fitz.open(str(pdf))
    try:
        pg = d[0]
        pix = pg.get_pixmap(dpi=dpi, colorspace=fitz.csRGB, alpha=False)
        arr = Image.frombytes("RGB", (pix.width, pix.height), pix.samples).convert("L")
        k = dpi / 72.0
        hit = tot = 0
        for w in pg.get_text("words"):
            x0, y0, x1, y1 = w[:4]
            box = (int(x0 * k), int(y0 * k), int(x1 * k), int(y1 * k))
            if box[2] <= box[0] or box[3] <= box[1]:
                continue
            tot += 1
            crop = arr.crop(box)
            px = list(crop.getdata())
            dark = sum(1 for v in px if v < 128)
            if px and dark / len(px) > 0.005:
                hit += 1
        return hit, tot, round(hit / tot, 3) if tot else 0.0
    finally:
        d.close()


def page_info(pdf: Path) -> dict:
    d = fitz.open(str(pdf))
    try:
        pg = d[0]
        txt = zh("".join(p.get_text() for p in d))
        return {"rect": (round(pg.rect.width), round(pg.rect.height)), "text": txt}
    finally:
        d.close()


# ---------------------------------------------------------------- 数据

def build() -> dict[str, Path]:
    ref = ref_img(SRC_TEXT)
    gt = gt_of(SRC_TEXT)
    print(f"基准：{SRC_TEXT.name} {ref.size} 像素，中文 {len(gt)} 字")
    made: dict[str, Path] = {}

    # EXIF 6 → 显示需顺时针 90°，故存储像素是「逆时针转 90」
    for tag, store_deg in ((6, 90), (8, 270)):
        buf = io.BytesIO()
        ref.rotate(store_deg, expand=True).save(buf, format="JPEG", quality=92, dpi=(DPI, DPI))
        buf.seek(0)
        im = Image.open(buf)
        ex = im.getexif()
        ex[274] = tag
        p = WORK / f"exif{tag}.jpg"
        im.save(p, format="JPEG", quality=92, exif=ex.tobytes())
        im.close()
        made[f"R{1 if tag == 6 else 2}"] = p

    tif = WORK / "tif_orient6.tif"
    ref.rotate(90, expand=True).save(tif, format="TIFF", dpi=(DPI, DPI), tiffinfo={274: 6})
    made["R3"] = tif

    for key, deg in (("R4", 90), ("R5", 270)):
        p = WORK / f"png_{key}.png"
        ref.rotate(deg, expand=True).save(p, dpi=(DPI, DPI))
        made[key] = p

    for key, deg in (("R6", 90), ("R7", 270)):
        # 用「正立 A4」做底，人为加 /Rotate：显示出来内容就是侧躺的，
        # 正好考「渲染后自动判向转正」这条路（0016 自带 /Rotate 270，做底会绕晕）
        p = WORK / f"pdf_{key}.pdf"
        d = fitz.open(str(SRC_NORMAL))
        d.xref_set_key(d[0].xref, "Rotate", str(deg))
        d.save(str(p))
        d.close()
        made[key] = p
    return made


# ---------------------------------------------------------------- 用例

#: 每个用例期望的产物页面尺寸（pt，±4）：产物必须和原件方向一致
WANT_RECT = {
    "R1": (605, 841),   # EXIF 6：转正是还原「所见」，页面竖
    "R2": (605, 841),   # EXIF 8
    "R3": (605, 841),   # TIFF Orientation=6
    "R4": (841, 605),   # 源图横躺 → 产物也横躺
    "R5": (841, 605),
    "R6": (841, 595),   # A4 竖版 + /Rotate 90 → 显示为横版
    "R7": (841, 595),
}


def main() -> int:
    try:
        requests.get(f"{BASE}/api/system", timeout=8)
    except Exception as e:  # noqa: BLE001
        print(f"服务未就绪：{e}")
        return 2
    shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir(parents=True, exist_ok=True)
    gt = gt_of(SRC_TEXT)
    made = build()

    # ---------------- 双层 PDF：自动转正 ----------------
    section("双层 PDF（image2pdf / split_merge）")
    for key, src in made.items():
        one = case_dir(key)
        shutil.copy2(src, one / src.name)
        target = "image2pdf" if src.suffix.lower() != ".pdf" else "split_merge"
        opts = {"output_format": "searchable"}
        if target == "split_merge":
            opts["rows"] = [{"volume_no": "V1", "file_no": "F1", "page_spec": "1", "title": "p"}]
        s = run(target, one, opts)
        pdf, _ = product_page(s, one)
        info = page_info(pdf)
        gt_use = gt_of(SRC_NORMAL) if key in ("R6", "R7") else gt
        seq = difflib.SequenceMatcher(None, gt_use, info["text"]).ratio()
        b = bag(gt_use, info["text"])
        # 期望的产物尺寸 = 「源图/页面显示」的尺寸（产物方向必须与原件一致）
        want = WANT_RECT[key]
        check(abs(info["rect"][0] - want[0]) <= 4 and abs(info["rect"][1] - want[1]) <= 4,
              f"{key} 产物方向与原件一致（{info['rect'][0]}×{info['rect'][1]}，期望 {want[0]}×{want[1]}）",
              info["rect"])
        check(seq > 0.85, f"{key} 文字顺序正确（序列相似度 {seq:.3f} > 0.85）", round(seq, 3))
        check(b > 0.95, f"{key} 文字识别完整（字符袋 {b:.3f}）", round(b, 3))
        hit, tot, ratio = ink_hit(pdf)
        check(tot > 0 and ratio > 0.85,
              f"{key} 文字框压在真实字形上（{hit}/{tot} = {ratio:.2f}）", ratio)
        if key in ("R4", "R5"):
            check(s.get("status") == "done", f"{key} 任务完成", s.get("status"))

    # ---------------- pdf2png 快路径 + /Rotate ----------------
    section("pdf2png 快路径尊重 /Rotate（R8/R9）")
    for key, deg in (("R8", 90), ("R9", 0)):
        one = case_dir(f"{key}_png")
        p = one / f"page_{deg}.pdf"
        d = fitz.open(str(SRC_TEXT))
        d.xref_set_key(d[0].xref, "Rotate", str(deg))
        d.save(str(p))
        shown = d[0].rect
        d.close()
        s = run("pdf2png", one, {})
        prods = sorted(list((one / "out").rglob("*.png")) + list((one / "out").rglob("*.png.zip")))
        check(bool(prods), f"{key} 有 png 产物", [x.get("status") for x in s.get("files", [])])
        if prods:
            im = open_product_image(prods[0])
            got = im.size
            im.close()
            want_landscape = shown.width > shown.height
            check((got[0] > got[1]) == want_landscape,
                  f"{key} 产物方向 == 页面显示方向（{got[0]}×{got[1]} vs 显示 "
                  f"{shown.width:.0f}×{shown.height:.0f}）", got)
            ratio = got[0] / max(got[1], 1)
            want_ratio = shown.width / max(shown.height, 1)
            check(abs(ratio - want_ratio) < 0.05, f"{key} 宽高比保持一致", round(ratio, 3))

    # ---------------- 开关：关掉自动转正 ----------------
    section("auto_rotate=false → 保持旧行为（R10）")
    one = case_dir("R10_off")
    shutil.copy2(made["R4"], one / made["R4"].name)
    s = run("image2pdf", one, {"output_format": "searchable", "auto_rotate": False})
    pdf, _ = product_page(s, one)
    info = page_info(pdf)
    check(info["rect"][0] > info["rect"][1],
          f"关掉后产物方向不变（{info['rect'][0]}×{info['rect'][1]} 横向）", info["rect"])

    # ---------------- 人工旋转兜底 ----------------
    section("rotate_deg=180 人工兜底（R11）")
    one = case_dir("R11_manual")
    flipped = one / "flip180.png"
    ref_img(SRC_TEXT).rotate(180, expand=True).save(flipped, dpi=(DPI, DPI))
    s = run("image2pdf", one, {"output_format": "searchable", "auto_rotate": False,
                               "rotate_deg": 180})
    pdf, _ = product_page(s, one)
    info = page_info(pdf)
    seq = difflib.SequenceMatcher(None, gt, info["text"]).ratio()
    check(seq > 0.9, f"180° 内容被人工转正（序列相似度 {seq:.3f}）", round(seq, 3))

    # ---------------- 不误转 ----------------
    section("不误转：超宽幅图纸 / 普通 A4（R12）")
    one = case_dir("R12_wide")
    for src in (SRC_WIDE, SRC_NORMAL):
        shutil.copy2(src, one / src.name)
    s = run("split_merge", one, {
        "output_format": "pdf",
        "rows": [{"volume_no": "V1", "file_no": "F1", "page_spec": "1", "title": "p1"},
                 {"volume_no": "V1", "file_no": "F2", "page_spec": "2", "title": "p2"}],
    })
    pdfs = sorted((one / "out").rglob("*.pdf"))
    check(len(pdfs) == 2, "两份产物", len(pdfs))
    dims = []
    for p in pdfs:
        d = fitz.open(str(p))
        r = d[0].rect
        d.close()
        dims.append((round(r.width), round(r.height)))
    wide = [d for d in dims if d[0] > d[1] * 2]
    a4 = [d for d in dims if d[1] > d[0] * 1.2]
    check(len(wide) == 1, f"超宽幅图纸仍横向（{wide}）", dims)
    check(len(a4) == 1, f"普通 A4 仍竖向（{a4}）", dims)
    check(s.get("archive", {}).get("rotated") == 0,
          "误判计数 rotated=0（宽幅/正常页没被转）", s.get("archive"))

    # ---------------- 汇总 ----------------
    print(f"\n{'=' * 64}")
    print(f"合计 {CHECKS} 项断言，失败 {len(FAILS)} 项")
    if FAILS:
        for f in FAILS:
            print(f"  - {f}")
        return 1
    print("ROTATE REGRESSION: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
