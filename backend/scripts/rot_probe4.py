# -*- coding: utf-8 -*-
"""旋转专项第四轮（收口）：快速路是否忽略 /Rotate + 栅格旋转的字符袋指标。

1. 单张内嵌图 + /Rotate 90 的页 → `pdf2png` 走快路径（直抽原图），看产物是否被转正；
2. 栅格图（PNG/TIFF/JPEG）像素旋转 90/270（含 EXIF/TIFF Orientation 标签）→
   双层 PDF 的页面朝向、文本字数、**字符袋相似度**（顺序不敏感）与序列相似度；
3. 产物渲染图落盘，供人眼核对。

用法：
    cd backend
    .venv\\Scripts\\python.exe scripts\\rot_probe4.py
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

import pymupdf as fitz
import requests
from PIL import Image

BASE = (os.environ.get("OV_BASE") or "http://127.0.0.1:8016").rstrip("/")
BACKEND = Path(__file__).resolve().parent.parent
WORK = BACKEND / "data" / "rot_probe4"
SRC_TEXT = Path(r"D:\projects\ov-archive\测试数据\集成考卷_衢宁120\0016.pdf")  # 1 张内嵌图 3505x2521
DPI = 120


def zh(t: str) -> str:
    return "".join(ch for ch in t if "\u4e00" <= ch <= "\u9fff")


def bag(a: str, b: str) -> float:
    ca, cb = Counter(a), Counter(b)
    if not ca:
        return 0.0
    return sum(min(ca[k], cb[k]) for k in ca) / len(a)


def run(target: str, one: Path, options: dict) -> dict:
    o = {"dpi": DPI, "output_format": "searchable", "keep_structure": True,
         "output_dir": str(one / "out"), **options}
    r = requests.post(f"{BASE}/api/tasks",
                      data={"target": target, "source_folder": str(one), "recursive": "true",
                            "options": json.dumps(o, ensure_ascii=False)}, timeout=120)
    if r.status_code != 200:
        return {"status": f"HTTP {r.status_code}"}
    tid = r.json()["task_id"]
    t0 = time.time()
    while time.time() - t0 < 600:
        s = requests.get(f"{BASE}/api/tasks/{tid}", timeout=30).json()
        if s["status"] in ("done", "error", "cancelled"):
            return s
        time.sleep(0.3)
    return {"status": "timeout"}


def case_dir(name: str) -> Path:
    d = WORK / "cases" / name
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True, exist_ok=True)
    return d


def main() -> int:
    try:
        requests.get(f"{BASE}/api/system", timeout=8)
    except Exception as e:  # noqa: BLE001
        print(f"服务未就绪：{e}")
        return 2
    shutil.rmtree(WORK, ignore_errors=True)
    (WORK / "shots").mkdir(parents=True, exist_ok=True)

    d0 = fitz.open(str(SRC_TEXT))
    gt = zh(d0[0].get_text())
    ref_img = Image.frombytes(
        "RGB", (d0[0].get_pixmap(dpi=DPI).width, d0[0].get_pixmap(dpi=DPI).height),
        d0[0].get_pixmap(dpi=DPI).samples)
    print(f"真值 {len(gt)} 字；参考图 {ref_img.size}（注意该页是 841x605 横幅）\n")
    d0.close()

    # ---------- 1. 快路径 + /Rotate ----------
    print("=== 1. pdf2png 快路径 vs /Rotate（该页正好 1 张内嵌图 3505x2521） ===")
    rows_fast = []
    for deg in (0, 90, 270):
        one = case_dir(f"fast_rot{deg}")
        d = fitz.open(str(SRC_TEXT))
        d.xref_set_key(d[0].xref, "Rotate", str(deg))
        p = one / f"page_rot{deg}.pdf"
        d.save(str(p))
        d.close()
        s = run("pdf2png", one, {})
        pngs = sorted((one / "out").rglob("*.png"))
        got = None
        if pngs:
            im = Image.open(pngs[0])
            got = im.size
            im.close()
        d = fitz.open(str(p))
        shown = d[0].rect
        d.close()
        rows_fast.append({"Rotate": deg, "页面显示 pt": f"{shown.width:.0f}x{shown.height:.0f}",
                          "pdf2png 产物": f"{got[0]}x{got[1]}" if got else "无"})
        print(f"  /Rotate {deg:<3} 页面显示 {shown.width:.0f}x{shown.height:.0f}pt"
              f"（120dpi 应为 {shown.width*DPI/72:.0f}x{shown.height*DPI/72:.0f}）"
              f" → pdf2png 产物 {got}")

    # ---------- 2. 栅格图旋转 ----------
    print("\n=== 2. 栅格图旋转 90/270（像素级 + EXIF/TIFF 标签） ===")
    inputs: dict[str, Path] = {}
    for deg in (90, 270):
        p = WORK / f"png_ccw{deg}.png"
        ref_img.rotate(deg, expand=True).save(p, dpi=(DPI, DPI))
        inputs[f"PNG 像素旋转 {deg}°"] = p
    for tag, deg in ((6, 270), (8, 90)):
        ip = WORK / f"jpg_exif{tag}.jpg"
        ref_img.rotate(deg, expand=True).save(ip, format="JPEG", quality=92, dpi=(DPI, DPI))
        im = Image.open(ip)
        ex = im.getexif()
        ex[274] = tag
        im.save(ip, format="JPEG", quality=92, exif=ex.tobytes())
        im.close()
        inputs[f"JPEG EXIF={tag}（标签说要转）"] = ip
    tp = WORK / "tif_orient6.tif"
    ref_img.save(tp, format="TIFF", dpi=(DPI, DPI), tiffinfo={274: 6})
    inputs["TIFF Orientation=6（像素正立）"] = tp

    rows = []
    for label, src in inputs.items():
        one = case_dir(label.replace(" ", "_").replace("=", "").replace("°", ""))
        shutil.copy2(src, one / src.name)
        s = run("image2pdf", one, {})
        pdfs = sorted((one / "out").rglob("*.pdf"))
        info: dict = {"输入": label}
        im = Image.open(src)
        info["源像素"] = f"{im.width}x{im.height}"
        info["标签"] = (im.getexif().get(274) if src.suffix.lower() in (".jpg", ".jpeg")
                        else im.tag_v2.get(274) if hasattr(im, "tag_v2") else None)
        im.close()
        if pdfs:
            d = fitz.open(str(pdfs[0]))
            try:
                pg = d[0]
                txt = zh("".join(p.get_text() for p in d))
                info["产物 pt"] = f"{pg.rect.width:.0f}x{pg.rect.height:.0f}"
                info["字数"] = len(txt)
                info["字符袋"] = round(bag(gt, txt), 3)
                info["序列"] = round(difflib.SequenceMatcher(None, gt, txt).ratio(), 3)
                info["样本"] = "".join(ch for ch in pg.get_text() if ch.strip())[:46]
                pix = pg.get_pixmap(dpi=DPI, colorspace=fitz.csRGB, alpha=False)
                Image.frombytes("RGB", (pix.width, pix.height), pix.samples).save(
                    WORK / "shots" / f"{label.replace(' ', '_').replace('=', '').replace('/', '')}.png")
            finally:
                d.close()
        rows.append(info)
        print(f"  {label:<28} 源 {info['源像素']} 标签={info['标签']} → 产物 {info['产物 pt']} "
              f"字数={info['字数']} 字符袋={info['字符袋']} 序列={info['序列']}")
        print(f"      样本：{info['样本']}")

    # ---------- 3. 结论用的对照：正立栅格 ----------
    one = case_dir("upright_png")
    up = WORK / "png_upright.png"
    ref_img.save(up, dpi=(DPI, DPI))
    shutil.copy2(up, one / up.name)
    s = run("image2pdf", one, {})
    pdfs = sorted((one / "out").rglob("*.pdf"))
    if pdfs:
        d = fitz.open(str(pdfs[0]))
        try:
            txt = zh("".join(p.get_text() for p in d))
            print(f"\n对照组（正立 PNG）：产物 {d[0].rect.width:.0f}x{d[0].rect.height:.0f} "
                  f"字数={len(txt)} 字符袋={bag(gt, txt):.3f} "
                  f"序列={difflib.SequenceMatcher(None, gt, txt).ratio():.3f}")
            print(f"  样本：{''.join(ch for ch in d[0].get_text() if ch.strip())[:60]}")
        finally:
            d.close()

    (WORK / "result.json").write_text(
        json.dumps({"fastpath": rows_fast, "raster": rows}, ensure_ascii=False, indent=1),
        encoding="utf-8")
    print(f"\n截图：{WORK / 'shots'}\n明细：{WORK / 'result.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
