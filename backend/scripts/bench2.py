"""实验：300dpi 等效大图下，det 边长与 rec batch 对 CPU 吞吐的影响（rapidocr v3）。"""
import json
import sys
import time
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rapidocr import RapidOCR  # noqa: E402

SAMPLES = Path(__file__).resolve().parent.parent / "data" / "samples"
ROUNDS = 3

BIG = {"Det.limit_side_len": 1280, "Det.limit_type": "max", "Rec.rec_batch_num": 16}

CONFIGS = [
    ("cpu  + 736/min + b6(默认)", {}),
    ("cpu  + 1280/max + b16", dict(params=dict(BIG))),
]


def main() -> int:
    img = Image.open(SAMPLES / "sample1.png").convert("RGB")
    big = img.resize((int(img.width * 1.5), int(img.height * 1.5)))  # ≈300dpi 等效
    arr = np_from_pil(big)
    print(f"样张: {big.size[0]}x{big.size[1]} (≈300dpi), 每配置 预热1 + {ROUNDS} 轮")
    results = []
    for name, kwargs in CONFIGS:
        eng = RapidOCR(**kwargs)
        eng(arr)  # 预热
        times, lines_n = [], 0
        for _ in range(ROUNDS):
            t0 = time.perf_counter()
            out = eng(arr)
            times.append((time.perf_counter() - t0) * 1000)
            res = out[0] if isinstance(out, tuple) else out
            txts = getattr(res, "txts", None)
            lines_n = len(txts) if txts else 0
        r = {
            "config": name,
            "lines": lines_n,
            "avg_ms": round(sum(times) / len(times), 1),
            "all_ms": [round(t, 1) for t in times],
        }
        results.append(r)
        print(json.dumps(r, ensure_ascii=False))

    (Path(__file__).resolve().parent.parent / "data" / "bench2_last.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return 0 if len(results) >= 2 else 1


def np_from_pil(img):
    import numpy as np

    return np.ascontiguousarray(np.asarray(img)[:, :, ::-1])


if __name__ == "__main__":
    sys.exit(main())
