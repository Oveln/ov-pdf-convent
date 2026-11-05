# -*- coding: utf-8 -*-
"""旋转 90/270 的输入对「OCR 双层 PDF」的影响实测。

构造 8 类输入，逐个走真实 API（image2pdf / pdf2png / split_merge），量三件事：
1. 产物页面的**朝向**（页面 pt 尺寸 / 渲染像素尺寸）是否跟源一致；
2. 双层 PDF 的**文本层字数**与**可读性**（与源页面真实文字做中文相似度）；
3. **文本层与图像是否对齐**（每条文本行的框内是否有墨迹）。

用法（服务需先启动，默认 8016）：
    cd backend
    .venv\\Scripts\\python.exe scripts\\rot_probe.py
"""
from __future__ import annotations

import difflib
import io
import json
import os
import shutil
import time
from pathlib import Path

import pymupdf as fitz
import requests
from PIL import Image, ImageOps

BASE = (os.environ.get("OV_BASE") or "http://127.0.0.1:8016").rstrip("/")
BACKEND = Path(__file__).resolve().parent.parent
WORK = BACKEND / "data" / "rot_probe"
SRC_PDF = Path(r"D:\projects\ov-archive\测试数据\集成考卷_衢宁120\0016.pdf")  # 1 页，686 个中文字
SRC_IMG_PDF = Path(r"D:\projects\ov-archive\测试数据\集成考卷_衢宁120\0006.pdf")  # 1 页，整页一张内嵌图
DPI = 120

ROWS: list[dict] = []


def zh(text: str) -> str:
    return "".join(ch for ch in text if "\u4e00" <= ch <= "\u9fff")


def truth_text() -> str:
    d = fitz.open(str(SRC_PDF))
    try:
        return zh("".join(p.get_text() for p in d))
    finally:
        d.close()


def render_src(dpi: int = DPI) -> Image.Image:
    d = fitz.open(str(SRC_PDF))
    try:
        pix = d[0].get_pixmap(dpi=dpi, colorspace=fitz.csRGB, alpha=False)
        return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    finally:
        d.close()


# ---------------------------------------------------------------- 造输入

def build_inputs() -> dict[str, Path]:
    shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir(parents=True, exist_ok=True)
    out: dict[str, Path] = {}
    img = render_src()

    # 1) 像素侧旋转（最常见的「扫歪了」）：图本身转了 90/270，没有任何元数据
    img.rotate(90, expand=True).save(WORK / "png_pix_rot90.png", dpi=(DPI, DPI))
    img.rotate(270, expand=True).save(WORK / "png_pix_rot270.png", dpi=(DPI, DPI))
    img.rotate(180, expand=True).save(WORK / "png_pix_rot180.png", dpi=(DPI, DPI))
    out["png 像素旋转90"] = WORK / "png_pix_rot90.png"
    out["png 像素旋转270"] = WORK / "png_pix_rot270.png"
    out["png 像素旋转180"] = WORK / "png_pix_rot180.png"

    # 2) JPEG 带 EXIF Orientation=6/8：像素是"躺着的"，元数据说"显示时转回来"
    #    EXIF 6 = 显示时顺时针转 90°，所以存储像素要先逆时针转 90°
    for tag, deg, name in ((6, 270, "jpg_exif6.jpg"), (8, 90, "jpg_exif8.jpg")):
        stored = img.rotate(deg, expand=True)
        buf = io.BytesIO()
        stored.save(buf, format="JPEG", quality=92, dpi=(DPI, DPI))
        buf.seek(0)
        im = Image.open(buf)
        exif = im.getexif()
        exif[274] = tag  # 0x0112 Orientation
        im.save(WORK / name, format="JPEG", quality=92, exif=exif.tobytes())
    out["jpg EXIF=6"] = WORK / "jpg_exif6.jpg"
    out["jpg EXIF=8"] = WORK / "jpg_exif8.jpg"

    # 3) TIFF 带 Orientation 标签（扫描仪常见）
    stored = img.rotate(270, expand=True)  # 躺着的像素
    tif = WORK / "tif_orient6.tif"
    stored.save(tif, format="TIFF", dpi=(DPI, DPI))
    im = Image.open(tif)
    im.tag_v2[274] = 6
    im.save(tif, format="TIFF", dpi=(DPI, DPI), tiffinfo={274: 6})
    out["tif Orientation=6"] = tif

    # 4) PDF 页面级 /Rotate 90 / 270（正规做法：像素正，靠页面属性转）
    for deg in (90, 270):
        d = fitz.open(str(SRC_PDF))
        d[0].set_rotation(deg)
        p = WORK / f"pdf_rotate_{deg}.pdf"
        d.save(str(p))
        d.close()
        out[f"pdf /Rotate {deg}"] = p

    # 5) 只有一张内嵌图的 PDF + /Rotate 90（考 pdf2png 的快路径）
    d = fitz.open(str(SRC_IMG_PDF))
    d[0].set_rotation(90)
    p = WORK / "pdf_img_rotate_90.pdf"
    d.save(str(p))
    d.close()
    out["pdf 整页图 /Rotate 90"] = p
    return out


# ---------------------------------------------------------------- 调 API

def run_task(target: str, folder: Path, options: dict) -> dict:
    o = {"dpi": DPI, "jpeg_quality": 80, "keep_structure": True,
         "output_dir": str(folder / "_out"), **options}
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


def page_probe(pdf: Path) -> dict:
    """产物页面：pt 尺寸、120dpi 像素尺寸、文本层字数、文本行框内墨迹命中率。"""
    d = fitz.open(str(pdf))
    try:
        pg = d[0]
        rect = pg.rect
        pix = pg.get_pixmap(dpi=DPI, colorspace=fitz.csRGB, alpha=False)
        arr = Image.frombytes("RGB", (pix.width, pix.height), pix.samples).convert("L")
        text = "".join(p.get_text() for p in d)
        k = DPI / 72.0
        hit = total = 0
        for b in pg.get_text("blocks"):
            x0, y0, x1, y1 = b[:4]
            total += 1
            box = (int(x0 * k), int(y0 * k), int(x1 * k), int(y1 * k))
            if box[2] <= box[0] or box[3] <= box[1]:
                continue
            crop = arr.crop(box)
            px = list(crop.getdata())
            dark = sum(1 for v in px if v < 128)
            if px and dark / len(px) > 0.005:
                hit += 1
        return {
            "page_pt": (round(rect.width), round(rect.height)),
            "px": (pix.width, pix.height),
            "chars": len(zh(text)),
            "ink_hit": f"{hit}/{total}",
            "ink_ratio": round(hit / total, 2) if total else None,
        }
    finally:
        d.close()


def note(label: str, target: str, product: Path | None, gt: str, extra: dict | None = None) -> None:
    row = {"输入": label, "方向": target, "产物": product.name if product else "—"}
    if product and product.suffix.lower() == ".pdf":
        info = page_probe(product)
        sim = difflib.SequenceMatcher(None, gt, "").ratio()
        d = fitz.open(str(product))
        try:
            got = zh("".join(p.get_text() for p in d))
        finally:
            d.close()
        sim = difflib.SequenceMatcher(None, gt, got).ratio() if gt else 0
        row.update({**info, "相似度": round(sim, 3)})
    elif product and product.suffix.lower() in (".png", ".jpg", ".tiff"):
        im = Image.open(product)
        row.update({"px": im.size, "chars": None, "ink_ratio": None, "相似度": None})
        im.close()
    else:
        row.update({"page_pt": None, "px": None, "chars": None, "ink_ratio": None, "相似度": None})
    if extra:
        row.update(extra)
    ROWS.append(row)


# ---------------------------------------------------------------- 主流程

def main() -> int:
    try:
        requests.get(f"{BASE}/api/system", timeout=8)
    except Exception as e:  # noqa: BLE001
        print(f"服务未就绪：{e}")
        return 2
    gt = truth_text()
    print(f"基准页：{SRC_PDF.name} 中文 {len(gt)} 字，渲染 {DPI}dpi")
    inputs = build_inputs()

    for label, path in inputs.items():
        one = WORK / "_case"
        shutil.rmtree(one, ignore_errors=True)
        one.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, one / path.name)

        if path.suffix.lower() == ".pdf":
            s = run_task("split_merge", one, {"output_format": "searchable",
                                              "rows": [{"volume_no": "V1", "file_no": "F1",
                                                        "page_spec": "1", "title": "单页"}]})
            pdfs = sorted((one / "_out").rglob("*.pdf"))
            note(label, "双层PDF(分件/合并读PDF)", pdfs[0] if pdfs else None, gt,
                 {"源页 pt": f"{fitz.open(str(path))[0].rect.width:.0f}x"
                             f"{fitz.open(str(path))[0].rect.height:.0f}"})
            # 同一源再走 pdf2png 看快路径是否尊重 /Rotate
            s2 = run_task("pdf2png", one, {})
            pngs = sorted((one / "_out").rglob("*.png"))
            note(label, "pdf2png(快路径)", pngs[0] if pngs else None, gt)
        else:
            s = run_task("image2pdf", one, {"output_format": "searchable"})
            pdfs = sorted((one / "_out").rglob("*.pdf"))
            im = Image.open(path)
            note(label, "双层PDF(image2pdf)", pdfs[0] if pdfs else None, gt,
                 {"源像素": im.size})
            im.close()

    # 打印表
    cols = ["输入", "方向", "产物", "源像素", "源页 pt", "page_pt", "px", "chars", "相似度", "ink_hit", "ink_ratio"]
    print()
    header = ["输入", "方向", "页面(pt)", "渲染像素", "文本字数", "相似度", "文本落墨"]
    print(" | ".join(f"{h:<14}" for h in header))
    print("-" * 110)
    for r in ROWS:
        print(" | ".join([
            f"{str(r['输入']):<14}", f"{str(r['方向']):<14}",
            f"{str(r.get('page_pt')):<14}", f"{str(r.get('px')):<14}",
            f"{str(r.get('chars')):<14}", f"{str(r.get('相似度')):<14}",
            f"{str(r.get('ink_hit')):<14}",
        ]))
    print()
    print("源像素 / 源页 pt 对照（用于判断产物是否被转正）：")
    for r in ROWS:
        if r.get("源像素") or r.get("源页 pt"):
            print(f"  {r['输入']:<16} {r['方向']:<24} 源像素={r.get('源像素')} 源页={r.get('源页 pt')}")
    (WORK / "result.json").write_text(json.dumps(ROWS, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n明细：{WORK / 'result.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
