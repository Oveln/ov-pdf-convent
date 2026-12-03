"""测试用工具函数：xlsx 网格读写、分件表行、OCR 行、任务轮询、资源回收。

被 ``conftest.py`` 与各测试模块共用；**只依赖 openpyxl / PIL / numpy**，不改变
被测代码的行为。
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np
from openpyxl import Workbook, load_workbook
from PIL import Image

# ---------------------------------------------------------------- xlsx


def write_grid_xlsx(path: str | Path, grid: Sequence[Sequence[Any]],
                    sheet_title: str | None = None) -> Path:
    """把二维网格原样写成 xlsx 的第一个工作表。"""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    ws = wb.active
    if sheet_title:
        ws.title = sheet_title
    for row in grid:
        ws.append(list(row))
    wb.save(str(out))
    wb.close()
    return out


def read_xlsx_grid(path: str | Path) -> list[list[Any]]:
    """读第一个工作表的单元格值（无表头假设）。"""
    wb = load_workbook(filename=str(path), data_only=True)
    try:
        ws = wb[wb.sheetnames[0]]
        return [list(r) for r in ws.iter_rows(values_only=True)]
    finally:
        wb.close()


def read_xlsx_rows(path: str | Path) -> list[dict[str, Any]]:
    """读第一个工作表并把首行当表头，返回 dict 列表（跳过整行为空的行）。"""
    grid = read_xlsx_grid(path)
    if not grid:
        return []
    header = ["" if c is None else str(c) for c in grid[0]]
    out: list[dict[str, Any]] = []
    for raw in grid[1:]:
        if all(c is None or str(c).strip() == "" for c in raw):
            continue
        out.append({h: (raw[i] if i < len(raw) else None) for i, h in enumerate(header)})
    return out


# ---------------------------------------------------------------- 分件表行


def sheet_row(volume_no: str = "V1", file_no: str = "F1", page_spec: str = "1",
              title: str = "题名", extra: str = "") -> dict[str, Any]:
    """构造一行分件表（键名与 ``sheet.POSITIONAL_FIELDS`` 一致）。"""
    return {
        "volume_no": volume_no,
        "file_no": file_no,
        "page_spec": page_spec,
        "title": title,
        "extra": extra,
    }


def sheet_rows(*specs: tuple[str, str, str], volume_no: str = "V1") -> list[dict[str, Any]]:
    """按 ``(file_no, page_spec, title)`` 简写批量造行。"""
    return [
        sheet_row(volume_no=volume_no, file_no=f, page_spec=p, title=t)
        for f, p, t in specs
    ]


# ---------------------------------------------------------------- OCR 行


def ocr_word(text: str, box) -> Any:
    from app.core.ocr.base import Word

    return Word(text=text, box=_box(box))


def ocr_line(text: str, box, score: float = 0.9, words: Iterable[Any] | None = None) -> Any:
    from app.core.ocr.base import Line

    return Line(text=text, score=score, box=_box(box),
                words=list(words) if words is not None else None)


def _box(box) -> np.ndarray:
    """``(x0, y0, x1, y1)`` → 4×2 数组（左上/右上/右下/左下，OCR 契约）。"""
    x0, y0, x1, y1 = (float(v) for v in box)
    return np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], dtype=float)


# ---------------------------------------------------------------- 图像


def make_image(size: tuple[int, int] = (60, 40), color: Any = "white",
               mode: str = "RGB") -> Image.Image:
    return Image.new(mode, size, color)


def text_page_image(lines: int = 8, size: tuple[int, int] = (600, 800)) -> Image.Image:
    """画若干「横排文字行」，用于方向判定的确定性输入。

    每行画**成串、宽度参差的短条**（模拟词），而不是整行通条：整行通条在 x 方向
    只有一条实心带，两个方向的条带厚度变异系数都是 0，判向预筛
    （``orient.band_thickness_cv``）分不出正立与侧躺 —— 唯一的区分来自「行厚一致、
    字宽参差」的不对称，所以 x 方向必须有参差的条带。
    """
    from PIL import ImageDraw

    img = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(img)
    top = size[1] // 10
    gap = size[1] // (lines + 3)
    bar_h = max(6, gap // 4)
    # 确定性「词宽」序列（相对页宽的比例），行内循环取用 → x 方向条带厚度参差
    fracs = (0.09, 0.035, 0.13, 0.055, 0.16, 0.025, 0.11, 0.06)
    sep = max(2, size[0] // 50)
    left, right = size[0] // 10, size[0] * 9 // 10
    for i in range(lines):
        y = top + i * gap
        x = left
        k = 0
        while x < right:
            w = min(max(3, int(size[0] * fracs[k % len(fracs)])), right - x)
            d.rectangle([x, y, x + w - 1, y + bar_h - 1], fill="black")
            x += w + sep
            k += 1
    return img


# ---------------------------------------------------------------- 轮询


def poll(api, base_url: str, tid: str, timeout: float = 180.0,
         interval: float = 0.15) -> dict[str, Any]:
    """轮询任务详情到终态（done / error / cancelled），超时抛 AssertionError。"""
    deadline = time.time() + timeout
    last: dict[str, Any] = {}
    while time.time() < deadline:
        r = api.get(f"{base_url}/api/tasks/{tid}", timeout=15)
        assert r.status_code == 200, f"查任务 {tid} 失败：{r.status_code} {r.text[:200]}"
        last = r.json()
        if last.get("status") not in ("queued", "running"):
            return last
        time.sleep(interval)
    raise AssertionError(f"任务 {tid} 超时未结束，最后状态：{last.get('status')}")


# ---------------------------------------------------------------- 回收


class Tracker:
    """记录用例创建的任务，结束时尽力清理（失败不影响断言）。"""

    def __init__(self, api, base_url: str) -> None:
        self.api = api
        self.base_url = base_url
        self.tasks: list[str] = []

    def task(self, tid: str) -> str:
        self.tasks.append(tid)
        return tid

    def close(self) -> None:
        for tid in reversed(self.tasks):
            try:
                self.api.delete(f"{self.base_url}/api/tasks/{tid}",
                                params={"delete_files": "true"}, timeout=20)
            except Exception:  # noqa: BLE001
                pass
