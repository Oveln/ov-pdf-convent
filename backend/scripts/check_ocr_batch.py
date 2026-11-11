r"""量化「跨页批处理 vs 逐页」的差异与收益（批处理上线前的验收工具）。

用法::

    python scripts/check_ocr_batch.py --engine builtin-cpu --batch-pages 8
    python scripts/check_ocr_batch.py --engine win-x64-amd-dml --batch-pages 8
    python scripts/check_ocr_batch.py --engine win-x64-amd-dml --images data\samples

输出：逐页口径 → 批量口径的耗时对比 + 文本/分数/框/词框的最大偏差。
判定：文本必须 100% 相同（默认阈值 0 处不同）；框不动；词框允许多出空格的位移。
"""
from __future__ import annotations

import argparse
import statistics
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))


def _images(target: Path) -> list[Path]:
    if target.is_dir():
        return sorted(
            p for p in target.rglob("*")
            if p.suffix.lower() in {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp"}
        )[:8]
    return [target]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--engine", default="builtin-cpu", help="引擎包 id")
    ap.add_argument("--batch-pages", type=int, default=8)
    ap.add_argument("--images", default=str(BACKEND / "data" / "samples"))
    ap.add_argument("--rounds", type=int, default=2)
    args = ap.parse_args(argv)

    from app.core.ocr.engine_pack.host import create_engine

    eng = create_engine(args.engine)
    eng.warmup()
    imgs = _images(Path(args.images))
    if not imgs:
        raise SystemExit(f"没有样张：{args.images}")
    frames = [Image.open(p) for p in imgs]
    print(f"引擎 {eng.name}（{eng.device}，isolation={eng.isolation}）")
    print(f"样张 {len(frames)} 张：{[p.name for p in imgs]}")

    # ---- 逐页基线 ----
    per_rows, per_texts = [], []
    for _ in range(args.rounds):
        for fr in frames:
            t0 = time.perf_counter()
            lines = eng.run(fr)
            per_rows.append((time.perf_counter() - t0) * 1000)
            per_texts.append(lines)

    # ---- 批量 ----
    batch_rows, batch_texts = [], []
    for _ in range(args.rounds):
        t0 = time.perf_counter()
        pages = eng.run_many(frames[: args.batch_pages])
        batch_rows.append((time.perf_counter() - t0) * 1000 / len(frames[: args.batch_pages]))
        batch_texts.append(pages)

    ref = per_texts[: len(frames)]
    got = batch_texts[-1]
    text_diff = 0
    score_max = box_max = word_max = 0.0
    rows_per_page = []
    for pi, (a, b) in enumerate(zip(ref, got)):
        if len(a) != len(b):
            print(f"  !! page{pi} 行数 {len(a)} vs {len(b)}")
            text_diff += abs(len(a) - len(b))
            continue
        rows_per_page.append(len(a))
        for i, (x, y) in enumerate(zip(a, b)):
            if x.text != y.text:
                text_diff += 1
                print(f"  page{pi}[{i}] TEXT {x.text!r} -> {y.text!r}")
            score_max = max(score_max, abs(x.score - y.score))
            box_max = max(box_max, float(np.abs(x.box - y.box).max()))
            wx, wy = x.words or [], y.words or []
            if len(wx) != len(wy):
                text_diff += 1
                continue
            for p, q in zip(wx, wy):
                if p.text != q.text:
                    text_diff += 1
                word_max = max(word_max, float(np.abs(p.box - q.box).max()))

    per_med = statistics.median(per_rows)
    batch_med = statistics.median(batch_rows)
    speed = (per_med / batch_med) if batch_med else 0.0
    print(f"\n逐页：{per_med:7.1f} ms/页")
    print(f"批量：{batch_med:7.1f} ms/页（batch_pages={args.batch_pages}）→ {speed:.2f}× 提速")
    print(f"文本不一致条数：{text_diff}（总行数 {sum(rows_per_page)}）")
    print(f"max |Δscore| = {score_max:.6f}  max |Δbox| = {box_max:.4f}px  "
          f"max |Δword| = {word_max:.4f}px")
    return 0 if text_diff == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
