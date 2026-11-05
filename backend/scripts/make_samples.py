"""生成本地测试样张：中文文本 PNG ×2 + 双页 TIFF（G4 优先）。"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

OUT = Path(__file__).resolve().parent.parent / "data" / "samples"
DPI = 200
W, H = int(8.27 * DPI), int(11.69 * DPI)  # A4

FONT_CANDIDATES = [
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\arial.ttf",
]

PARA = [
    "OV 双层 PDF 转换器 端到端测试样张",
    "",
    "本项目用于 TIFF、PNG 与双层 PDF 之间的互相转换。",
    "在 AMD Radeon RX 7800 XT 显卡上进行 OCR 加速，",
    "目标是在 i5-12400F 平台上达到高吞吐与高识别率。",
    "",
    "技术要点：",
    "1. PyMuPDF 组装图像层与不可见文本层；",
    "2. PP-OCR 中文识别，低置信度行会在预览中标红；",
    "3. 流水线并行：解码、识别、组装三阶段独立伸缩；",
    "4. 支持多页 TIFF 与 CCITT G4 压缩。",
    "",
    "The quick brown fox jumps over the lazy dog 0123456789。",
]


def font(size: int):
    for p in FONT_CANDIDATES:
        if Path(p).exists():
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    return ImageFont.load_default()


def make_page(idx: int) -> Image.Image:
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    d.text((120, 120), f"测试样张 {idx}/3", font=font(44), fill="black")
    y = 240
    for line in PARA:
        d.text((120, y), line, font=font(30), fill=(20, 20, 20))
        y += 58
    d.rectangle([120, y + 40, W - 120, y + 44], fill="black")
    return img


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    pages = [make_page(i) for i in (1, 2, 3)]
    pages[0].save(OUT / "sample1.png", dpi=(DPI, DPI))
    pages[0].save(OUT / "sample1.jpg", dpi=(DPI, DPI), quality=90)
    pages[1].save(OUT / "sample2.png", dpi=(DPI, DPI))
    bilevel = [p.convert("1") for p in pages]
    try:
        bilevel[0].save(
            OUT / "sample_multi.tiff", save_all=True, append_images=bilevel[1:],
            compression="group4", dpi=(DPI, DPI),
        )
    except Exception:
        bilevel[0].save(
            OUT / "sample_multi.tiff", save_all=True, append_images=bilevel[1:],
            compression="tiff_lzw", dpi=(DPI, DPI),
        )
    print("样张已生成:", OUT)


if __name__ == "__main__":
    main()
