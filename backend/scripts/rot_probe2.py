# -*- coding: utf-8 -*-
"""旋转 90/270 专项实测（第二轮）：客观判定产物朝向 + 文本层可读性。

对每个输入：
  1. 走真实 API 生成双层 PDF；
  2. 把产物第 1 页渲成图，和"正立参考图"做 0/90/180/270 四种旋转的图像相关性比对，
     取最相似的角度 → **产物朝向**（0 = 正立，90/270 = 躺着）；
  3. 取文本层字数与前 60 字样本，和真值做中文相似度 → **可读性**。

用法：
    cd backend
    .venv\\Scripts\\python.exe scripts\\rot_probe2.py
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
import numpy as np
import requests
from PIL import Image

BASE = (os.environ.get("OV_BASE") or "http://127.0.0.1:8016").rstrip("/")
BACKEND = Path(__file__).resolve().parent.parent
WORK = BACKEND / "data" / "rot_probe2"
SHOTS = WORK / "shots"
SRC_PDF = Path(r"D:\projects\ov-archive\测试数据\集成考卷_衢宁120\0016.pdf")
DPI = 120
THUMB = (160, 220)


def zh(t: str) -> str:
    return "".join(ch for ch in t if "\u4e00" <= ch <= "\u9fff")


def ref_upright() -> tuple[Image.Image, str]:
    """正立参考：第 1 页渲染图 + 第 1 页中文真值。"""
    d = fitz.open(str(SRC_PDF))
    try:
        pix = d[0].get_pixmap(dpi=DPI, colorspace=fitz.csRGB, alpha=False)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        return img, zh(d[0].get_text())
    finally:
        d.close()


def build(ref: Image.Image) -> dict[str, Path]:
    shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir(parents=True, exist_ok=True)
    SHOTS.mkdir(parents=True, exist_ok=True)
    out: dict[str, Path] = {}
    # 像素级旋转（PIL 正角度 = 逆时针）
    for deg in (90, 270):
        p = WORK / f"png_pix_ccw{deg}.png"
        ref.rotate(deg, expand=True).save(p, dpi=(DPI, DPI))
        out[f"PNG 像素旋转 {deg}°"] = p
    # JPEG EXIF Orientation
    for tag, deg in ((6, 270), (8, 90)):
        stored = ref.rotate(deg, expand=True)  # 存储像素是躺着的
        buf = io.BytesIO()
        stored.save(buf, format="JPEG", quality=92, dpi=(DPI, DPI))
        buf.seek(0)
        im = Image.open(buf)
        ex = im.getexif()
        ex[274] = tag
        p = WORK / f"jpg_exif{tag}.jpg"
        im.save(p, format="JPEG", quality=92, exif=ex.tobytes())
        out[f"JPEG EXIF Orientation={tag}"] = p
    # TIFF Orientation 标签
    p = WORK / "tif_orient6.tif"
    ref.rotate(270, expand=True).save(p, format="TIFF", dpi=(DPI, DPI),
                                      tiffinfo={274: 6})
    out["TIFF Orientation=6"] = p
    # PDF 页面级 /Rotate
    for deg in (90, 270):
        d = fitz.open(str(SRC_PDF))
        d[0].set_rotation(deg)
        q = WORK / f"pdf_rotate{deg}.pdf"
        d.save(str(q))
        d.close()
        out[f"PDF /Rotate {deg}"] = q
    return out


def run(target: str, one: Path, options: dict) -> dict:
    o = {"dpi": DPI, "output_format": "searchable", "keep_structure": True,
         "output_dir": str(one / "out"), **options}
    r = requests.post(f"{BASE}/api/tasks",
                      data={"target": target, "source_folder": str(one), "recursive": "true",
                            "options": json.dumps(o, ensure_ascii=False)}, timeout=120)
    if r.status_code != 200:
        return {"status": f"HTTP {r.status_code}", "files": []}
    tid = r.json()["task_id"]
    t0 = time.time()
    while time.time() - t0 < 600:
        s = requests.get(f"{BASE}/api/tasks/{tid}", timeout=30).json()
        if s["status"] in ("done", "error", "cancelled"):
            return s
        time.sleep(0.3)
    return {"status": "timeout", "files": []}


def orient_of(img: Image.Image, ref: Image.Image) -> tuple[int, float]:
    """把 img 依次旋转 0/90/180/270，与 ref 缩略图比相关性，返回最像的角度。"""
    a = np.asarray(ref.convert("L").resize(THUMB), dtype=np.float32)
    best, best_r = -1, -2.0
    for deg in (0, 90, 180, 270):
        cand = img.convert("L").rotate(-deg, expand=True).resize(THUMB)  # 旋转回去
        b = np.asarray(cand, dtype=np.float32)
        if b.shape != a.shape:
            continue
        r = float(np.corrcoef(a.ravel(), b.ravel())[0, 1])
        if r > best_r:
            best, best_r = deg, r
    return best, round(best_r, 3)


def main() -> int:
    try:
        requests.get(f"{BASE}/api/system", timeout=8)
    except Exception as e:  # noqa: BLE001
        print(f"服务未就绪：{e}")
        return 2
    ref, gt = ref_upright()
    print(f"正立参考：{ref.size} 像素，中文真值 {len(gt)} 字")

    rows = []
    for label, src in build(ref).items():
        one = WORK / "_case"
        shutil.rmtree(one, ignore_errors=True)
        one.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, one / src.name)

        if src.suffix.lower() == ".pdf":
            s = run("split_merge", one, {"rows": [{"volume_no": "V1", "file_no": "F1",
                                                   "page_spec": "1", "title": "单页"}]})
            pdfs = sorted((one / "out").rglob("*.pdf"))
        else:
            s = run("image2pdf", one, {})
            pdfs = sorted((one / "out").rglob("*.pdf"))
        prod = pdfs[0] if pdfs else None

        row = {"输入": label, "status": s.get("status")}
        if src.suffix.lower() == ".pdf":
            d = fitz.open(str(src))
            row["源页 pt"] = f"{d[0].rect.width:.0f}x{d[0].rect.height:.0f}"
            row["源 /Rotate"] = d[0].rotation
            d.close()
        else:
            im = Image.open(src)
            row["源像素"] = f"{im.width}x{im.height}"
            row["源 Orientation 标签"] = (im.getexif().get(274)
                                          if src.suffix.lower() in (".jpg", ".jpeg")
                                          else im.tag_v2.get(274) if hasattr(im, "tag_v2") else None)
            im.close()

        if prod:
            d = fitz.open(str(prod))
            try:
                pg = d[0]
                row["产物 pt"] = f"{pg.rect.width:.0f}x{pg.rect.height:.0f}"
                pix = pg.get_pixmap(dpi=DPI, colorspace=fitz.csRGB, alpha=False)
                prod_img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                txt = zh("".join(p.get_text() for p in d))
                sample = "".join(ch for ch in "".join(p.get_text() for p in d) if ch.strip())[:60]
            finally:
                d.close()
            ang, conf = orient_of(prod_img, ref)
            row["产物像素"] = f"{prod_img.width}x{prod_img.height}"
            row["产物朝向"] = f"{ang}°"
            row["朝向置信"] = conf
            row["文本字数"] = len(txt)
            row["相似度"] = round(difflib.SequenceMatcher(None, gt, txt).ratio(), 3)
            row["文本样本"] = sample
            name = label.replace(" ", "_").replace("/", "").replace("°", "")
            prod_img.save(SHOTS / f"{name}.png")
        rows.append(row)
        print(f"  {label:<24} status={row['status']:<6} 产物朝向={row.get('产物朝向')} "
              f"字数={row.get('文本字数')} 相似度={row.get('相似度')}")

    (WORK / "result.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n=== 明细 ===")
    for r in rows:
        print(f"\n[{r['输入']}] {r.get('源页 pt') or r.get('源像素')} "
              f"标签={r.get('源 Orientation 标签')} /Rotate={r.get('源 /Rotate')}")
        print(f"  产物 {r.get('产物 pt')} → 朝向 {r.get('产物朝向')}（相关性 {r.get('朝向置信')}）")
        print(f"  文本层 {r.get('文本字数')} 字  相似度 {r.get('相似度')}")
        print(f"  样本：{r.get('文本样本')}")
    print(f"\n产物截图：{SHOTS}\n明细：{WORK / 'result.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
