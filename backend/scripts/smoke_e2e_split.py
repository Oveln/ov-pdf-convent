# -*- coding: utf-8 -*-
"""端到端冒烟：真实 Pipeline 跑 split_merge（pdf / tif 输出，免 OCR）。"""
import sys, time
from pathlib import Path
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

tmp = Path(__file__).resolve().parent / ".smoke_tmp"
src = tmp / "src"
src.mkdir(parents=True, exist_ok=True)

def mkframe(i):
    img = Image.new("RGB", (300, 200), (255, 255, 255))
    for x in range(0, 300, 10):
        for y in range(0, 200, 10):
            img.putpixel((x, y), ((i * 7 + x) % 256, (i * 13 + y) % 256, 128))
    return img

saved = []
for k in range(6):
    p = src / f"p{k+1:03d}.png"
    mkframe(k).save(p)
    saved.append((p.name, p))

ROWS = [
    {"volume_no": "V1", "file_no": "001-001", "page_spec": "1-3", "title": "甲"},
    {"volume_no": "V1", "file_no": "001-002", "page_spec": "4-6", "title": "乙"},
]

from app import pipeline as pl

def run(fmt):
    out = tmp / f"out_{fmt}"
    t = pl.pipeline.create_task(
        "split_merge",
        {"output_format": fmt, "rows": [dict(r) for r in ROWS], "layout": "by_volume",
         "export_catalog": False, "skip_existing": False, "output_dir": str(out)},
        list(saved),
    )
    for _ in range(600):
        if t.status in ("done", "error", "cancelled"):
            break
        time.sleep(0.05)
    assert t.status == "done", (t.status, t.error, [f.error for f in t.files])
    outs = sorted(Path(o["path"]) for f in t.files for o in f.outputs)
    assert len(outs) == 2, outs
    assert all(f.status == "done" for f in t.files), [(f.name, f.status, f.pages_done) for f in t.files]
    assert all(f.pages_done == 3 for f in t.files), [(f.name, f.pages_done) for f in t.files]
    for o in outs:
        assert o.exists() and o.stat().st_size > 0
        assert not o.with_name(o.name + ".part").exists(), o
    print(fmt, "OK:", [o.name for o in outs])

run("pdf")
run("tif")

# 案卷合并路径也过一遍（merge_volume → merge_volume_pdfs，与流式组装衔接）
out = tmp / "out_merge"
t = pl.pipeline.create_task(
    "split_merge",
    {"output_format": "pdf", "rows": [dict(r) for r in ROWS], "layout": "by_volume",
     "export_catalog": False, "skip_existing": False, "merge_volume": True,
     "output_dir": str(out)},
    list(saved),
)
for _ in range(600):
    if t.status in ("done", "error", "cancelled"):
        break
    time.sleep(0.05)
assert t.status == "done", (t.status, t.error)
vol = out / "V1" / "V1_案卷.pdf"
assert vol.exists(), sorted(p.name for p in (out / "V1").iterdir())
import pymupdf as fitz
d = fitz.open(vol)
assert d.page_count == 6 and len(d.get_toc()) == 2, (d.page_count, d.get_toc())
d.close()
print("merge_volume OK: V1_案卷.pdf 6页 2书签")
print("E2E PASS")
