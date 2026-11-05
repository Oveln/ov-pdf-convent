# -*- coding: utf-8 -*-
"""旋转专项第三轮：真实形态的 /Rotate 页 + 快路径 vs 渲染路径。

要点：`Page.set_rotation()` 会连带改写 mediabox，造出来的文件不代表扫描仪产物；
这里直接改 PDF 的 `/Rotate` 键（`doc.xref_set_key(xref, "Rotate", "90")`），
得到的才是「像素/内容正立、靠页面属性转 90°」的真实形态。

测三件事：
1. `page.rect` / `get_pixmap` 是否把 /Rotate 算进去（= image2pdf、PageStream 读到的帧）；
2. `pdf2png` 的快路径（直抽内嵌原图）是否忽略 /Rotate；
3. 双层 PDF 的文本层是否可读。

用法：
    cd backend
    .venv\\Scripts\\python.exe scripts\\rot_probe3.py
"""
from __future__ import annotations

import difflib
import json
import os
import shutil
import time
from pathlib import Path

import pymupdf as fitz
import requests
from PIL import Image

BASE = (os.environ.get("OV_BASE") or "http://127.0.0.1:8016").rstrip("/")
BACKEND = Path(__file__).resolve().parent.parent
WORK = BACKEND / "data" / "rot_probe3"
SRC_TEXT = Path(r"D:\projects\ov-archive\测试数据\集成考卷_衢宁120\0016.pdf")   # 文本页 595x842
SRC_IMG = Path(r"D:\projects\ov-archive\测试数据\集成考卷_衢宁120\0006.pdf")    # 整页一张图
DPI = 120


def zh(t: str) -> str:
    return "".join(ch for ch in t if "\u4e00" <= ch <= "\u9fff")


def gt_text() -> str:
    d = fitz.open(str(SRC_TEXT))
    try:
        return zh(d[0].get_text())
    finally:
        d.close()


def make_rotated(src: Path, deg: int, dst: Path) -> None:
    """只改 /Rotate 键（不动 mediabox），模拟扫描仪的「页面属性旋转」。"""
    d = fitz.open(str(src))
    try:
        xref = d[0].xref
        d.xref_set_key(xref, "Rotate", str(deg))
        d.save(str(dst))
    finally:
        d.close()


def probe_pdf(path: Path, title: str) -> dict:
    d = fitz.open(str(path))
    try:
        pg = d[0]
        rect = pg.rect
        mb = pg.mediabox
        pix = pg.get_pixmap(dpi=DPI, colorspace=fitz.csRGB, alpha=False)
        imgs = pg.get_images(full=True)
        raw = None
        if len(imgs) == 1:
            ext = d.extract_image(imgs[0][0])
            raw = (ext["width"], ext["height"])
        out = {
            "文件": title,
            "/Rotate": pg.rotation,
            "mediabox": f"{mb.width:.0f}x{mb.height:.0f}",
            "rect(显示)": f"{rect.width:.0f}x{rect.height:.0f}",
            "get_pixmap@120": f"{pix.width}x{pix.height}",
            "页内嵌图数": len(imgs),
            "内嵌原图": f"{raw[0]}x{raw[1]}" if raw else "—",
        }
        return out
    finally:
        d.close()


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


def product_info(pdf: Path, gt: str) -> dict:
    d = fitz.open(str(pdf))
    try:
        pg = d[0]
        txt = zh("".join(p.get_text() for p in d))
        return {
            "产物 pt": f"{pg.rect.width:.0f}x{pg.rect.height:.0f}",
            "文本字数": len(txt),
            "序列相似度": round(difflib.SequenceMatcher(None, gt, txt).ratio(), 3),
            "字符袋相似度": round(bag_sim(gt, txt), 3),
            "样本": "".join(ch for ch in pg.get_text() if ch.strip())[:50],
        }
    finally:
        d.close()


def bag_sim(a: str, b: str) -> float:
    """字符多重集重合率（对顺序不敏感）：看"字是不是都认出来了"。"""
    from collections import Counter
    ca, cb = Counter(a), Counter(b)
    if not ca:
        return 0.0
    common = sum(min(ca[k], cb[k]) for k in ca)
    return common / max(len(a), 1)


def main() -> int:
    try:
        requests.get(f"{BASE}/api/system", timeout=8)
    except Exception as e:  # noqa: BLE001
        print(f"服务未就绪：{e}")
        return 2
    shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir(parents=True, exist_ok=True)
    gt = gt_text()
    print(f"文本页真值 {len(gt)} 字；统一 {DPI}dpi\n")

    made: dict[str, Path] = {}
    for deg in (0, 90, 270):
        p = WORK / f"text_rotate{deg}.pdf"
        make_rotated(SRC_TEXT, deg, p)
        made[f"文本页 /Rotate {deg}"] = p
    for deg in (0, 90):
        p = WORK / f"img_rotate{deg}.pdf"
        make_rotated(SRC_IMG, deg, p)
        made[f"整页图 /Rotate {deg}"] = p

    print("=== 1. 页面几何与渲染（= image2pdf / PageStream 看到的帧） ===")
    geo = [probe_pdf(p, k) for k, p in made.items()]
    hdr = ["文件", "/Rotate", "mediabox", "rect(显示)", "get_pixmap@120", "页内嵌图数", "内嵌原图"]
    print(" | ".join(f"{h:<14}" for h in hdr))
    for g in geo:
        print(" | ".join(f"{str(g[h]):<14}" for h in hdr))

    print("\n=== 2. 双层 PDF（split_merge，读 PDF 走 page_to_pil） ===")
    rows = []
    for label, src in made.items():
        one = WORK / "_case"
        shutil.rmtree(one, ignore_errors=True)
        one.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, one / src.name)
        s = run("split_merge", one, {"rows": [{"volume_no": "V1", "file_no": "F1",
                                              "page_spec": "1", "title": "p1"}]})
        pdfs = sorted((one / "out").rglob("*.pdf"))
        info = product_info(pdfs[0], gt) if pdfs else {"status": s.get("status")}
        rows.append({"输入": label, **info})
        print(f"  {label:<20} status={s.get('status'):<6} 产物={info.get('产物 pt')} "
              f"字数={info.get('文本字数')} 序列={info.get('序列相似度')} "
              f"字符袋={info.get('字符袋相似度')}")
        if pdfs:
            d = fitz.open(str(pdfs[0]))
            pix = d[0].get_pixmap(dpi=DPI, colorspace=fitz.csRGB, alpha=False)
            Image.frombytes("RGB", (pix.width, pix.height), pix.samples).save(
                WORK / f"prod_{label.replace(' ', '_').replace('/', '')}.png")
            d.close()

    print("\n=== 3. pdf2png：快路径是否尊重 /Rotate ===")
    for label in ("整页图 /Rotate 0", "整页图 /Rotate 90"):
        src = made[label]
        one = WORK / "_case2"
        shutil.rmtree(one, ignore_errors=True)
        one.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, one / src.name)
        s = run("pdf2png", one, {})
        pngs = sorted((one / "out").rglob("*.png"))
        if not pngs:
            print(f"  {label:<20} 无 png 产物 status={s.get('status')}")
            continue
        im = Image.open(pngs[0])
        print(f"  {label:<20} 产物 {im.width}x{im.height}  "
              f"（页面显示 {geo[[g['文件'] for g in geo].index(label)]['rect(显示)']} / "
              f"内嵌原图 {geo[[g['文件'] for g in geo].index(label)]['内嵌原图']}）")
        im.close()

    (WORK / "result.json").write_text(
        json.dumps({"geo": geo, "双层": rows}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n明细：{WORK / 'result.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
