"""CPU 引擎基准：同一样张多轮，输出每页耗时。"""
import json
import sys
import time
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.ocr.onnx_engine import OnnxRapidEngine  # noqa: E402

SAMPLES = Path(__file__).resolve().parent.parent / "data" / "samples"
ROUNDS = int(sys.argv[1]) if len(sys.argv) > 1 else 3


def main() -> int:
    img = Image.open(SAMPLES / "sample1.png")
    print(f"样张: {img.size[0]}x{img.size[1]} @200dpi, {ROUNDS} 轮")
    eng = OnnxRapidEngine()
    eng.warmup()
    times, lines_first = [], 0
    for i in range(ROUNDS):
        t0 = time.perf_counter()
        lines = eng.run(img)
        ms = (time.perf_counter() - t0) * 1000
        times.append(ms)
        if i == 0:
            lines_first = len(lines)
    r = {
        "engine": eng.name,
        "rounds": ROUNDS,
        "lines": lines_first,
        "avg_ms": round(sum(times) / len(times), 1),
        "all_ms": [round(t, 1) for t in times],
    }
    print(json.dumps(r, ensure_ascii=False))
    (Path(__file__).resolve().parent.parent / "data" / "bench_last.json").write_text(
        json.dumps(r, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
