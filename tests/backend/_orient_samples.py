# -*- coding: utf-8 -*-
"""合成「真实中文档案版式」页面，供判向回归使用（Pillow + 系统中文字体）。

背景：稀疏合成图（``_helpers.text_page_image`` 的黑条）在旧「空白比」判据下
测试全绿，但对真实中文档案页毫无区分度 —— 中文行间空白 ≈ 字间空白，墨迹在
两个方向都是近似均匀的网格。判向回归必须用**真字形渲染的整页**（300dpi A4，
2480×3508，宋/黑/楷/微软雅黑 × 正文/表格行 × 22/26/32/40px）。

没有所需中文字体的机器整组 skip（缺 simsun 不该假红）。
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

WIN_FONTS = Path(r"C:\Windows\Fonts")
#: 常用中文字体（宋体 / 黑体 / 楷体 / 微软雅黑）
FONT_IDS: tuple[str, ...] = ("simsun", "simhei", "simkai", "msyh")
#: 正文字号（px，300dpi 下 ≈ 5.6~10.7pt 的小字到四号字）
BODY_SIZES: tuple[int, ...] = (22, 26, 32, 40)
#: 版式：正文段落 / 表格行（固定列位）
LAYOUTS: tuple[str, ...] = ("body", "table")

FONT_FILES: dict[str, str] = {
    "simsun": "simsun.ttc",
    "simhei": "simhei.ttf",
    "simkai": "simkai.ttf",
    "msyh": "msyh.ttc",
}

_BODY_TEXT = (
    "XX市档案馆  全宗号 0042  目录号 3  案卷号 128",
    "案卷题名：关于市政基础设施建设项目的批复文件",
    "保管期限：永久    密级：内部    归档日期：2024-03-15",
    "一、原则同意你委组织实施本项目，项目总投资控制在批复概算以内。",
    "二、项目单位要严格执行招标投标、工程监理和竣工验收等基本建设程序，",
    "    确保工程质量、施工安全和建设工期，不得转包和违法分包。",
    "三、资金来源：市财政拨款 1200 万元，其余资金由项目单位自筹解决。",
    "四、请项目单位据此办理相关手续，及时报送项目实施方案和进度报告。",
    "五、本批复自印发之日起生效，有效期两年，需要延期的应当提前申请。",
    "六、项目建设过程中如遇重大问题，请及时报告我委并抄送有关部门。",
    "七、请按照档案管理有关规定，及时收集、整理本项目文件材料归档。",
    "附件：1. 项目可行性研究报告  2. 初步设计文件  3. 投资估算表",
    "XX市发展和改革委员会  2024年3月12日印发",
)
_TABLE_HEADER = ("序号", "文号", "责任者", "日期", "保管期限")
_TABLE_VALUES = ("1", "档发〔2024〕12号 市政基础设施建设", "市政府办公厅、市发展改革委",
                 "2024-03-12 09:30", "永久保存")

_PAGE_SIZE = (2480, 3508)   # 300dpi A4


def available_fonts() -> list[str]:
    """本机实际可用的字体 id（文件存在才算）。"""
    return [n for n in FONT_IDS if (WIN_FONTS / FONT_FILES[n]).is_file()]


def fonts_or_skip() -> None:
    """缺任一样张字体就 ``pytest.skip``，写明缺哪些、为什么需要。"""
    import pytest

    missing = [n for n in FONT_IDS if n not in available_fonts()]
    if missing:
        pytest.skip(f"缺中文字体 {missing}（{WIN_FONTS}）："
                    f"判向回归样张需要真字形渲染的整页，稀疏合成图测不出真实版式的判据")


def make_page(font: str, layout: str, px: int) -> Image.Image:
    """画一页 300dpi A4（2480×3508）白底黑字中文档案页。

    ``font`` ∈ :data:`FONT_IDS`，``layout`` ∈ :data:`LAYOUTS`，
    ``px`` 为字号像素。每次现画（不缓存：一张页 ≈ 26MB，缓存 32 张太占内存）。
    """
    img = Image.new("RGB", _PAGE_SIZE, "white")
    d = ImageDraw.Draw(img)
    f = ImageFont.truetype(str(WIN_FONTS / FONT_FILES[font]), px)
    top = int(_PAGE_SIZE[1] * 0.06)
    line_h = int(px * 1.9)
    margin = int(_PAGE_SIZE[0] * 0.08)
    if layout == "body":
        n_lines = len(_BODY_TEXT)
        for i in range(max(n_lines, 28)):
            y = top + i * line_h
            if y + px > _PAGE_SIZE[1]:
                break
            text = _BODY_TEXT[i % n_lines]
            # 行长参差：每 3 行截短一次，模拟真实段落的右缘参差
            if i % 3 == 1:
                text = text[: len(text) // 2]
            if text:
                d.text((margin, y), text, font=f, fill="black")
    else:  # table：固定列位的字段行
        cols = [margin, margin + 260, margin + 900, margin + 1560, margin + 2000]
        for x, header in zip(cols, _TABLE_HEADER):
            d.text((x, top), header, font=f, fill="black")
        for r in range(27):
            y = top + (r + 1) * line_h
            if y + px > _PAGE_SIZE[1]:
                break
            for x, v in zip(cols, _TABLE_VALUES):
                d.text((x, y), v, font=f, fill="black")
    return img
