"""方向处理：EXIF/TIFF 标签转正 + 侧躺页（90/270）自动判向。

分两层，成本不同，按需调用：

1. **零成本层**（只读元数据）：:func:`exif_transposed` —— 按 `Orientation` 标签把图转正。
   读图时无条件调用（手机、扫描仪、"元数据转正"的 JPEG/TIFF 全在这里解决）。

**产物方向不变**：判出的角度只用来「把图转正再 OCR」，帧本身不转 —— 输出页面与源
文件一致，文字层再由 :func:`unrotate_point` 映射回原位、并写成旋转文本（见
``core/searchable.py``）。

2. **低成本层**（纯 numpy，几~几十 ms）：:func:`looks_sideways` —— 预筛「文字是否
   侧躺」。判据是 :func:`band_thickness_cv`：把墨迹按行/列投影，高于阈值的连续段
   算一条「条带」，取各条带厚度的变异系数（std/mean）。中文档案版式里行间空白 ≈
   字间空白，墨迹在两个方向都是近似均匀的网格，空白比/投影对比度都分不出正立与
   侧躺；唯一实测有效的几何不对称是「正立页文本行厚度一致（CV_y 小）、字宽参差
   （CV_x 大），侧躺页正好相反」（真字体渲染 4 字体 × 3 版式 × 2 角度实测分离
   3~20 倍）。**极端长宽比的长卷不参与判定**，避免把总平面图这类超宽幅页转错。

3. **判据层**（一次小图 OCR）：投影只是预筛，窄栏排版的正常页也会「列空白多」。
   真判据是 OCR 框的形态：横排文字框扁而宽（h/w ≈ 0.1、竖排占比 0），侧躺文字框
   高而窄（h/w ≈ 4.3、竖排占比 0.83）。:func:`vertical_ratio` ≥ 0.6 才认定侧躺。

4. **贵的层**（再两次小图 OCR）：90 与 270 投影分不出来，拿缩略图分别试转各跑一次
   OCR，用 :func:`align_score`（左缘一致性）二选一 —— 不能用识别分，因为 cls 会把
   每条线单独摆正，正立与颠倒的分数几乎一样（0.971 vs 0.984）。
"""
from __future__ import annotations

from typing import Any, Iterable

import numpy as np
from PIL import Image, ImageOps

#: EXIF / TIFF 的 Orientation 标签号
ORIENTATION_TAG = 0x0112
#: 判向用的缩略图长边（超过就缩）
DETECT_SIDE = 1000
#: 长宽比超过这个值视为长卷/宽幅图，不参与侧躺判定
MAX_ASPECT = 8.0
#: 墨迹阈值（灰度 < 该值算墨迹）
INK_THRESHOLD = 180
#: 一行/一列里墨迹像素占比低于此值算「空白」（进日志/证据，不参与判定）
BLANK_RATIO = 0.02
#: 条带厚度的变异系数比值线：``cv_x < cv_y * 该值`` 才算「疑似侧躺」
CV_SIDEWAYS_RATIO = 0.85
#: 投影轮廓高于该墨迹占比才算「有条带」（那一行/列有字）
BAND_PROFILE_THRESHOLD = 0.012
#: 投影里厚度小于该像素数的连续段不算条带（毛边/噪点）
BAND_MIN_THICKNESS = 3
#: 两个方向的条带数**都**少于该值 → 整页没有可判的行/列结构，不判
#: （只要求单方向会误伤「字距均匀、列向条带少」的真实侧躺页）
MIN_BANDS = 6
#: 算 CV 用的缩略图长边（比 DETECT_SIDE 略大，条带结构更完整）
CV_DETECT_SIDE = 1200
#: 判定所需最少墨迹覆盖率（整页几乎没有字的页不判）
MIN_INK = 0.005
#: OCR 层面的最少行数 / 竖排框占比
MIN_BOXES = 6
VERTICAL_BOX_RATIO = 0.6
#: 单个文本框的「竖排」判据：高 / 宽 超过它
BOX_TALL = 1.5


def exif_transposed(img: Image.Image) -> tuple[Image.Image, int]:
    """按 ``Orientation`` 标签转正；返回 ``(图, 顺时针角度)``。

    没有标签或标签为 1（正常）时原样返回（仍是副本，不持有文件句柄）。
    角度只用于日志/统计，调用方不需要自己再做一次旋转。
    """
    # 标签必须在 load() 之前读：Pillow 13 的 TIFF 在 load() 之后 getexif() 里
    # 已经取不到 274（Orientation），角度会被误报成 0（像素仍正确转正）。
    try:
        tag = int(img.getexif().get(ORIENTATION_TAG) or 0)
    except Exception:
        tag = 0
    img.load()
    out = ImageOps.exif_transpose(img)
    if out is None:  # 老版本 Pillow 在无需转正时返回 None
        out = img.copy()
    if tag in (1, 0):
        return out, 0
    deg = {3: 180, 4: 180, 5: 90, 6: 90, 7: 270, 8: 270}.get(tag, 0)
    return out, deg


def downscale(img: Image.Image, side: int = DETECT_SIDE) -> Image.Image:
    """等比缩到长边 ``side`` 以内（判向用，不影响产物）。"""
    w, h = img.size
    longest = max(w, h)
    if longest <= side:
        return img
    k = side / float(longest)
    return img.resize((max(1, int(w * k)), max(1, int(h * k))), Image.BILINEAR)


def _ink_mask(img: Image.Image) -> np.ndarray:
    gray = np.asarray(img.convert("L"), dtype=np.uint8)
    return (gray < INK_THRESHOLD).astype(np.float32)


def _band_runs(on: np.ndarray) -> np.ndarray:
    """布尔投影轮廓 → 连续 True 段的长度数组（向量化，比逐元素循环快一个量级）。"""
    padded = np.concatenate(([False], on.astype(bool), [False]))
    edges = np.flatnonzero(np.diff(padded.astype(np.int8)))
    return (edges[1::2] - edges[0::2]).astype(np.float32)


def _bands(ink: np.ndarray, axis: int) -> np.ndarray:
    """沿 ``axis`` 方向投影，取「墨迹条带」的厚度数组（过滤掉噪点段）。"""
    prof = ink.mean(axis=axis)
    runs = _band_runs(prof > BAND_PROFILE_THRESHOLD)
    return runs[runs >= BAND_MIN_THICKNESS]


def _band_cv(w: np.ndarray) -> float:
    """条带厚度的变异系数（std/mean）；没有有效条带时给一个大哨兵值。"""
    if w.size == 0 or float(w.mean()) == 0.0:
        return 9.0
    return float(w.std() / w.mean())


def _cv_pair(ink: np.ndarray) -> tuple[float, float]:
    """返回 ``(cv_y, cv_x)``：行 / 列方向「墨迹条带」厚度的变异系数。

    :func:`band_thickness_cv` 与 :func:`looks_sideways` 共用，避免两处内联同一套
    投影→条带→CV 计算（改判据时只改这里）。
    """
    hw = _bands(ink, 1)   # 沿 y 切：文本行的厚度
    vw = _bands(ink, 0)   # 沿 x 切：字/词块的厚度
    return _band_cv(hw), _band_cv(vw)


def band_thickness_cv(img: Image.Image) -> tuple[float, float]:
    """返回 ``(cv_y, cv_x)``：行 / 列方向「墨迹条带」厚度的变异系数。

    中文档案版式里行间空白 ≈ 字间空白（墨迹在两方向都是近似均匀的网格），
    空白比/投影对比度都分不出正立与侧躺；唯一实测有效的几何判据是**条带
    厚度的参差度**：正立页文本行厚度一致（cv_y 小）、字宽参差（cv_x 大），
    侧躺页正好相反。真字体渲染 4 字体 × 3 版式 × 2 角度实测分离 3~20 倍。
    """
    small = downscale(img, CV_DETECT_SIDE)
    ink = _ink_mask(small)
    return _cv_pair(ink)


def looks_sideways(img: Image.Image) -> tuple[bool, dict]:
    """纯投影预筛「页面是否侧躺」。返回 ``(是否侧躺, 证据)``。

    判据是 :func:`band_thickness_cv` 的条带厚度不对称（正立页行厚一致、
    字宽参差，侧躺页相反）；两个方向的条带数都太少的页证据不足，不判。
    证据里带 ``row_blank`` / ``col_blank`` / ``cv_y`` / ``cv_x``，写进日志便于复现。
    """
    w, h = img.size
    if w < 32 or h < 32:
        return False, {"skip": "too-small"}
    aspect = max(w, h) / float(min(w, h) or 1)
    if aspect > MAX_ASPECT:
        return False, {"skip": f"aspect={aspect:.1f}"}
    small = downscale(img, CV_DETECT_SIDE)
    ink = _ink_mask(small)
    if float(ink.mean()) < MIN_INK:
        return False, {"skip": "blank-page"}
    rows = ink.mean(axis=1)   # 每行墨迹占比
    cols = ink.mean(axis=0)   # 每列墨迹占比
    row_blank = float((rows < BLANK_RATIO).mean())
    col_blank = float((cols < BLANK_RATIO).mean())
    hw = _bands(ink, 1)
    vw = _bands(ink, 0)
    cv_y, cv_x = _cv_pair(ink)
    # 只在「两个方向条带都太少」时不判：整页连 6 条行/列结构都没有的页，
    # OCR 层的 MIN_BOXES 也过不了，提前放弃。不能要求**两个方向都** ≥MIN_BANDS：
    # 字距均匀的真实侧躺页列向条带会很少（实测 msyh 32px 正文列条带只有 4~6 条），
    # 一刀切会把真侧躺页漏掉（漏判 = 静默不转正，比误报贵得多）。
    thin = hw.size < MIN_BANDS and vw.size < MIN_BANDS
    sideways = (not thin and cv_x < cv_y * CV_SIDEWAYS_RATIO)
    ev = {"row_blank": round(row_blank, 3), "col_blank": round(col_blank, 3),
          "cv_y": round(cv_y, 3), "cv_x": round(cv_x, 3),
          "bands_y": int(hw.size), "bands_x": int(vw.size),
          "aspect": round(aspect, 1), "px": small.size}
    if thin:
        ev["skip"] = "too-few-bands"
    ev["sideways"] = sideways
    return sideways, ev


def box_is_tall(box: Any) -> bool:
    xs = [float(p[0]) for p in box]
    ys = [float(p[1]) for p in box]
    w = max(xs) - min(xs)
    h = max(ys) - min(ys)
    return h > w * BOX_TALL


def vertical_ratio(lines: Iterable[Any]) -> float:
    """OCR 行框里「竖排框」的占比（侧躺页会接近 1）。"""
    boxes = [ln.box for ln in lines if getattr(ln, "box", None) is not None]
    if not boxes:
        return 0.0
    tall = sum(1 for b in boxes if box_is_tall(b))
    return tall / len(boxes)


def text_score(lines: Iterable[Any]) -> float:
    """OCR 质量分：识别字数 × 平均置信度（用于 90/270 二选一）。"""
    total = 0
    weighted = 0.0
    for ln in lines:
        text = str(getattr(ln, "text", "") or "").strip()
        if not text:
            continue
        n = len(text) if not text.isascii() else max(1, len(text) // 2)
        total += n
        weighted += n * float(getattr(ln, "score", 0.0) or 0.0)
    if not total:
        return 0.0
    return weighted / total * min(total / 20.0, 1.0)


def align_score(lines: Iterable[Any]) -> float:
    """左缘一致性：``sd(右缘) - sd(左缘)``，**越大越像正立**。

    为什么不用识别分数：rapidocr 的 cls 会把每条文本线单独转正，正立与
    上下颠倒的候选识别分几乎一样（实测 0.971 vs 0.984），分不出来。
    而正文左对齐：正立时**左缘整齐、右缘参差** → sd(左) 小、sd(右) 大，该值为**正**；
    上下颠倒后左右互换，值为**负**。实测正立页 sample1.png 为 +85.2。
    右对齐的页面对这个判据不敏感（两种候选符号都翻），因此只做**相对比较**：
    两个候选里取**更大**的那个（调用方 ``pipeline._orient_frame``）。
    """
    xs0: list[float] = []
    xs1: list[float] = []
    for ln in lines:
        box = getattr(ln, "box", None)
        if box is None:
            continue
        vals = [float(p[0]) for p in box]
        xs0.append(min(vals))
        xs1.append(max(vals))
    if len(xs0) < 3:
        return 0.0
    return float(np.std(xs1) - np.std(xs0))


def unrotate_point(x: float, y: float, deg: int, size: tuple[float, float]) -> tuple[float, float]:
    """把「转正后」的坐标映射回原图坐标（``deg`` = :func:`rotate_cw` 用过的角度）。

    ``rotate_cw(img, deg)`` 是「顺时针转 deg」；这里做它的逆变换。``size`` 是**原图**
    的 (宽, 高)，单位与 x/y 一致（像素或页面点都行，只要别混用）。
    """
    w, h = float(size[0]), float(size[1])
    deg %= 360
    if deg == 0:
        return x, y
    if deg == 90:      # 顺时针 90：up = (h - y, x)
        return y, h - x
    if deg == 180:     # 顺时针 180：up = (w - x, h - y)
        return w - x, h - y
    if deg == 270:     # 顺时针 270：up = (y, w - x)
        return w - y, x
    return x, y


def unrotate_box(
    box: tuple[float, float, float, float], deg: int, size: tuple[float, float]
) -> tuple[float, float, float, float]:
    """把「转正后」的矩形映射回原图（取映射后两角的外接矩形）。"""
    x0, y0, x1, y1 = box
    ax0, ay0 = unrotate_point(x0, y0, deg, size)
    ax1, ay1 = unrotate_point(x1, y1, deg, size)
    return min(ax0, ax1), min(ay0, ay1), max(ax0, ax1), max(ay0, ay1)


def rotate_cw(img: Image.Image, deg: int) -> Image.Image:
    """顺时针旋转 ``deg`` 度（PIL 正角度是逆时针，这里取反）。"""
    deg %= 360
    if deg == 0:
        return img
    return img.rotate(-deg, expand=True)
