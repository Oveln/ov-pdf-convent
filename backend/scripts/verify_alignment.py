"""文本层对齐度量化验证（字符级）。

生成双层 PDF 后，用 PyMuPDF rawdict 抽取每个字符的 bbox，
与 OCR 词/字框（换算到 PDF 坐标）按"同字符 + 同行 y 带 + 最近 x"匹配，
统计 Δx0 / Δy0，验证隐形文本层与可见文字的位置对齐。
"""
import sys
from pathlib import Path

import fitz
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import searchable  # noqa: E402
from app.core.ocr.factory import create_engine  # noqa: E402

SAMPLES = Path(__file__).resolve().parent.parent / "data" / "samples"
DPI = 200
OUT = Path(__file__).resolve().parent.parent / "data" / "alignment_test.pdf"


def main() -> int:
    img = Image.open(SAMPLES / "sample1.png")
    # 统一走工厂：GPU/DML 档已移除，直接 new OnnxRapidEngine(use_dml=...) 是历史写法
    eng = create_engine("cpu")
    lines = eng.run(img)
    searchable.build_searchable_pdf(
        [img], [lines], DPI, 80, OUT, meta={"title": "alignment-test"}
    )

    k = 72.0 / DPI
    ocr_units = []  # (char, x0, y0) in pt —— 多字词取首字符代表
    n_lines_with_words = 0
    for ln in lines:
        if ln.words:
            n_lines_with_words += 1
        for w in ln.words or []:
            xs = [float(p[0]) for p in w.box]
            ys = [float(p[1]) for p in w.box]
            t = w.text.strip()
            if not t:
                continue
            ocr_units.append((t[0], min(xs) * k, min(ys) * k))

    doc = fitz.open(str(OUT))
    page = doc[0]
    raw = page.get_text("rawdict")
    doc.close()

    pdf_chars = []  # (char, x0, y0)
    for block in raw.get("blocks", []):
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                for ch in span.get("chars", []):
                    x0, y0, _, _ = ch["bbox"]
                    pdf_chars.append((ch["c"], x0, y0))

    matched, dxs, dys, skipped_lines = 0, [], [], len(lines) - n_lines_with_words
    for c, ox, oy in ocr_units:
        best = None
        for pc, px, py in pdf_chars:
            if pc != c:
                continue
            if abs(py - oy) > 10:  # 同行 y 带
                continue
            d = abs(px - ox)
            if best is None or d < best:
                best = d
        if best is not None:
            matched += 1
            dxs.append(best)

    total = len(ocr_units)
    print(f"OCR 字符框: {total}（{skipped_lines} 行混排回退整行）")
    print(f"PDF 字符匹配: {matched}")
    if dxs:
        print(f"Δx 平均 {sum(dxs)/len(dxs):.2f}pt / 最大 {max(dxs):.2f}pt（1pt≈{1/72*25.4:.2f}mm）")
    ok = (
        total > 0
        and matched / max(total, 1) >= 0.85
        and (not dxs or sum(dxs) / len(dxs) < 3.0)
    )
    print("对齐校验:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
