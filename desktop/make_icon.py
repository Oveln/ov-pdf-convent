"""生成桌面图标 icon.ico（窗口 / 安装包 / 任务栏用）。

图形与 ``desktop/icon.svg`` 一致（同一几何，改一处要同时改另一处）：
深石板圆角底板 + 蓝色底页 + 白色上页 = 双层 PDF（图像层 + 文字层）。
用纯 PIL 绘制、不依赖浏览器渲染，构建机上跑得动即可。
"""
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent / "icon.ico"
PNG = Path(__file__).resolve().parent / "icon-256.png"
SIZES = (16, 24, 32, 48, 64, 128, 256)

BASE = (15, 23, 42, 255)      # #0f172a 底板
BACK = (37, 99, 235, 255)     # #2563eb 底页
FRONT = (248, 250, 252, 255)  # #f8fafc 上页


def draw(size: int) -> Image.Image:
    """按 512 坐标系的同一几何，在目标像素尺寸上直接绘制（不做二次缩放）。"""
    k = size / 512.0
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, size - 1, size - 1], radius=108 * k, fill=BASE)
    d.rounded_rectangle(
        [68 * k, 64 * k, (68 + 288) * k - 1, (64 + 336) * k - 1], radius=32 * k, fill=BACK
    )
    d.rounded_rectangle(
        [156 * k, 128 * k, (156 + 288) * k - 1, (128 + 320) * k - 1], radius=32 * k, fill=FRONT
    )
    return img


def main() -> None:
    master = draw(max(SIZES))
    imgs = [draw(s) for s in SIZES]
    master.save(OUT, format="ICO", sizes=[(s, s) for s in SIZES], append_images=imgs[1:])
    draw(256).save(PNG, format="PNG")
    print("icon:", OUT, "sizes:", SIZES)
    print("png:", PNG)


if __name__ == "__main__":
    main()