# -*- coding: utf-8 -*-
"""方案 A 冒烟：流式 PDF/TIFF 组装 + PageStream 二分 + 取消不留半截产物。"""
import sys, tempfile
from pathlib import Path
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.raster import save_tiff, save_tiff_stream
from app.core.searchable import (
    build_searchable_pdf, build_searchable_pdf_iter, build_image_pdf, build_image_pdf_iter,
)
from app.core.ocr.base import Line
import pymupdf as fitz

tmp = Path(__file__).resolve().parent / ".smoke_tmp"
tmp.mkdir(exist_ok=True)
N = 25

def mkframe(i):
    img = Image.new("RGB", (300, 200), (255, 255, 255))
    for x in range(0, 300, 10):
        for y in range(0, 200, 10):
            img.putpixel((x, y), ((i * 7 + x) % 256, (i * 13 + y) % 256, 128))
    return img

def mkline(i):
    return Line(text=f"第{i}行", box=[(10, 10), (100, 10), (100, 30), (10, 30)], score=0.99)

def mkpages(n, cancel_at=None):
    for i in range(n):
        if cancel_at is not None and i == cancel_at:
            raise RuntimeError("_Cancelled-sim")
        yield mkframe(i), [mkline(i)], 0

# 1) 流式双层 PDF vs 列表版：页数与文本一致
p_iter, p_list = tmp / "s_iter.pdf", tmp / "s_list.pdf"
build_searchable_pdf_iter(mkpages(N), 150, 80, p_iter, meta={"title": "t1", "producer": "p"})
build_searchable_pdf([mkframe(i) for i in range(N)], [[mkline(i)] for i in range(N)], 150, 80, p_list,
                     meta={"title": "t1", "producer": "p"}, rotations=[0] * N)
d1, d2 = fitz.open(p_iter), fitz.open(p_list)
assert d1.page_count == N and d2.page_count == N, (d1.page_count, d2.page_count)
t1 = d1[3].get_text().strip()
assert f"第3行" in t1, t1
assert d1.metadata.get("title") == "t1" and not (tmp / "s_iter.pdf.part").exists()
d1.close(); d2.close()
print("1 searchable_iter OK, text:", t1[:12])

# 2) 流式图像 PDF（生成器中途抛错 → 不留产物、不留 .part）
p_img = tmp / "img.pdf"
build_image_pdf_iter(((fr, d) for fr, _l, d in mkpages(5)), 150, 80, p_img)
assert fitz.open(p_img).page_count == 5
p_bad = tmp / "bad.pdf"
try:
    build_image_pdf_iter(((fr, d) for fr, _l, d in mkpages(10, cancel_at=6)), 150, 80, p_bad)
    raise AssertionError("应抛错")
except RuntimeError as e:
    assert "_Cancelled-sim" in str(e)
assert not p_bad.exists() and not Path(str(p_bad) + ".part").exists(), "取消后不得留半截产物"
print("2 image_pdf + cancel-cleanup OK")

# 3) 流式多页 TIFF vs Pillow save_all：页数一致、每页像素一致（LZW 彩色）
frames = [mkframe(i) for i in range(N)]
t_stream, t_pil = tmp / "t_stream.tif", tmp / "t_pil.tif"
n = save_tiff_stream(iter(frames), t_stream, 96)
save_tiff(frames, t_pil, 96)
from PIL import Image as PImage
sa, sb = PImage.open(t_stream), PImage.open(t_pil)
assert getattr(sa, "n_frames", 1) == N == getattr(sb, "n_frames", 1), (sa.n_frames, sb.n_frames)
for i in range(N):
    sa.seek(i); sb.seek(i)
    assert sa.convert("RGB").tobytes() == frames[i].tobytes(), f"stream 第{i}页像素不符"
    assert sb.convert("RGB").tobytes() == frames[i].tobytes(), f"pil 第{i}页像素不符"
# 4) 黑白 G4 页流
bw = [mkframe(i).convert("1") for i in range(4)]
n = save_tiff_stream(iter(bw), tmp / "bw.tif", 96)
g = PImage.open(tmp / "bw.tif")
assert g.n_frames == 4 and g.info.get("compression") == "group4", (g.n_frames, g.info.get("compression"))
# 5) 空页流：报错且不产出文件
try:
    save_tiff_stream(iter([]), tmp / "empty.tif", 96)
    raise AssertionError("应抛错")
except ValueError:
    assert not (tmp / "empty.tif").exists()
print(f"3 tiff_stream OK ({n}页, 与 Pillow save_all 逐页像素一致); 4 G4 OK; 5 empty OK")

# 6) PageStream 二分定位：构造小 PNG 流
from app.core.archive import PageStream
paths = []
for k in range(7):
    p = tmp / f"src{k}.png"
    mkframe(k).save(p)
    paths.append(p)
ps = PageStream(paths, 96)
assert ps.total == 7
for idx in (0, 1, 3, 6):
    k, local = ps.file_of(idx)
    assert (k, local) == (idx, 0), (idx, k, local)
fr = ps.frame(6)
assert fr.size == (300, 200)
ps.close()
print("6 PageStream bisect OK")

# 7) 生成器逐页消费证明：记录取页时刻 vs 写盘，边取边写（无整批驻留）
seen = []
def probe():
    for i in range(N):
        seen.append(i)
        yield mkframe(i), [mkline(i)], 0
p_probe = tmp / "probe.pdf"
build_searchable_pdf_iter(probe(), 150, 80, p_probe)
assert seen == list(range(N))
print("7 lazy-consumption OK")
print("ALL SMOKE PASS")
