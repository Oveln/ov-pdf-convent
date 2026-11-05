"""生成桌面图标 icon.ico（托盘/EXE 用）。"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

OUT = Path(__file__).resolve().parent / "icon.ico"


def main() -> None:
    img = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([12, 12, 244, 244], radius=44, fill=(16, 185, 129, 255))
    try:
        f = ImageFont.truetype(r"C:\Windows\Fonts\msyhbd.ttc", 92)
        d.text((128, 126), "OV", fill="white", font=f, anchor="mm")
    except Exception:
        d.text((128, 128), "OV", fill="white", anchor="mm")
    img.save(OUT, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print("icon:", OUT)


if __name__ == "__main__":
    main()
