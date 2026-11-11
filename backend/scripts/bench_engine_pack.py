"""引擎包基准：同一样张，不同后端跑同一套代码，输出每页耗时与文本一致率。

用法::

    python scripts/bench_engine_pack.py                            # 全部可用包
    python scripts/bench_engine_pack.py --engines builtin-cpu,win-x64-amd-dml
    python scripts/bench_engine_pack.py --batch-pages 8            # 覆盖跨页批处理页数
    python scripts/bench_engine_pack.py --batch-pages 1            # 关掉批处理（逐页基线）

结果写 ``backend/data/bench_engine_pack.json``；``text_same_as_baseline`` 相对
**第一个成功的引擎**（默认是 CPU 逐页基线）算文本一致率 —— 批处理会改变 rec 的
padding 组成，个别行可能多出空格，这个数字就是拿来判断「值不值得开」的。
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from pathlib import Path

from PIL import Image

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

OUT_JSON = BACKEND / "data" / "bench_engine_pack.json"


def _images(target: str) -> list[Path]:
    p = Path(target)
    if p.is_dir():
        return sorted(
            x for x in p.rglob("*")
            if x.suffix.lower() in {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp"}
        )[:6]
    return [p]


def _flat(lines) -> str:
    return "\n".join(x.text for x in lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--engines", default="", help="逗号分隔；默认=所有可用包")
    ap.add_argument("--images", default=str(BACKEND / "data" / "samples"))
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--batch-pages", type=int, default=0,
                    help="跨页批处理页数；0=按引擎包声明，1=逐页")
    ap.add_argument("--out", default=str(OUT_JSON))
    args = ap.parse_args(argv)

    # 必须在 create_engine 之前设置（settings 是导入期快照 → 直接改模块属性）
    if args.batch_pages:
        import app.settings as st

        st.OCR_BATCH_PAGES = args.batch_pages
        os.environ["OV_OCR_BATCH_PAGES"] = str(args.batch_pages)

    from app.core.ocr.engine_pack.host import create_engine, list_engines

    if args.engines.strip():
        wanted = [x.strip() for x in args.engines.split(",") if x.strip()]
    else:
        wanted = [r["id"] for r in list_engines() if r["usable"]]

    imgs = _images(args.images)
    if not imgs:
        raise SystemExit(f"没有可用样张：{args.images}")
    print(f"样张 {len(imgs)} 张，每个引擎 {args.rounds} 轮：{[i.name for i in imgs]}")

    frames = [Image.open(p) for p in imgs]
    results: list[dict] = []
    baseline_texts: list[str] | None = None
    for pack_id in wanted:
        try:
            eng = create_engine(pack_id)
        except Exception as exc:  # noqa: BLE001
            print(f"[skip] {pack_id}: {type(exc).__name__}: {exc}")
            results.append({"pack": pack_id, "ok": False, "error": str(exc)})
            continue
        try:
            eng.warmup()
            batch = int(getattr(eng, "batch_pages", 1) or 1)
            rows, texts = [], []
            for _ in range(args.rounds):
                if batch > 1:
                    t0 = time.perf_counter()
                    pages = eng.run_many(frames)
                    per_page = (time.perf_counter() - t0) * 1000 / max(len(frames), 1)
                    rows.append(per_page)
                    texts.extend(_flat(p) for p in pages)
                else:
                    for fr in frames:
                        t0 = time.perf_counter()
                        lines = eng.run(fr)
                        rows.append((time.perf_counter() - t0) * 1000)
                        texts.append(_flat(lines))
            median = statistics.median(rows)
            if baseline_texts is None:
                baseline_texts = texts
                same = 1.0
            else:
                ref = baseline_texts[: len(texts)]
                same = sum(1 for a, b in zip(texts, ref) if a == b) / max(len(ref), 1)
            results.append({
                "pack": pack_id,
                "ok": True,
                "name": eng.name,
                "device": eng.device,
                "isolation": eng.isolation,
                "batch_pages": batch,
                "median_ms": round(median, 1),
                "min_ms": round(min(rows), 1),
                "max_ms": round(max(rows), 1),
                "pages_per_s": round(1000.0 / median, 2) if median else 0,
                "text_same_as_baseline": round(same, 3),
                "note": eng.note,
            })
            print(f"[ok] {pack_id:26s} {median:7.0f} ms/页  batch={batch:<2d} "
                  f"一致率 {same:.0%}  {eng.device}")
        finally:
            close = getattr(eng.impl, "close", None)
            if callable(close):
                close()

    Path(args.out).write_text(
        json.dumps({"at": time.strftime("%Y-%m-%d %H:%M:%S"), "results": results},
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"→ {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
