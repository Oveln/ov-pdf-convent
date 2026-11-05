"""依赖冒烟测试：pymupdf 关键 API + rapidocr v3 可用性。"""
import pymupdf as fitz
import onnxruntime

print("pymupdf:", fitz.__doc__)
print("providers:", onnxruntime.get_available_providers())

doc = fitz.open()
page = doc.new_page(width=200, height=100)
page.insert_text(fitz.Point(10, 50), "中文测试hello", fontsize=12, fontname="china-s", render_mode=3)
b = doc.tobytes()
doc2 = fitz.open(stream=b, filetype="pdf")
t = doc2[0].get_text()
print("invisible-text roundtrip:", repr(t), "OK" if "中文测试" in t else "FAIL")

from rapidocr import RapidOCR  # noqa: E402

print("rapidocr import OK")
eng = RapidOCR()
import numpy as np  # noqa: E402

img = np.full((48, 240, 3), 255, dtype=np.uint8)
out = eng(img)
print("rapidocr blank-run OK, type:", type(out).__name__)
