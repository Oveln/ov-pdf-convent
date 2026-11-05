"""OCR 引擎统一数据结构。"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class Word:
    text: str
    box: np.ndarray  # 4x2，页面像素坐标（中文=单字框，英文=词框）


@dataclass
class Line:
    text: str
    score: float
    box: np.ndarray  # 4x2，页面像素坐标
    words: list | None = None  # list[Word]，可选；用于隐形文本层按词定位
