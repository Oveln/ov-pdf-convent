"""任务 12 A：独立 uvicorn 的提交可用性基准，不计后台转换时间。

用法：python tests/backend/benchmark_api_offload.py --root <待测仓库根目录>
数据和输出位于系统临时目录；只暂停后台任务执行，保留真实扫描、数页、登记和解析。
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import io
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from urllib.request import Request, urlopen

import pymupdf
from openpyxl import Workbook


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="ov-offload-bench-") as work:
        work = Path(work)
        source = work / "pdfs"
        source.mkdir()
        doc = pymupdf.open()
        doc.new_page()
        pdf = doc.tobytes()
        doc.close()
        for i in range(8000):
            (source / f"{i:05}.pdf").write_bytes(pdf)
        wb = Workbook(write_only=True)
        ws = wb.create_sheet()
        ws.append(["案卷级档号", "文件级档号", "页号", "题名", "备注"])
        for i in range(8000):
            ws.append(["001", f"001-{i:05}", str(i + 1), "测试分件表", ""])
        stream = io.BytesIO()
        wb.save(stream)
        boundary = "ov-offload-benchmark"
        sheet_body = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
                      'filename="sheet.xlsx"\r\n\r\n').encode() + stream.getvalue()
        sheet_body += f"\r\n--{boundary}--\r\n".encode()
        fields = {"target": "direct_merge", "source_folder": str(source), "options": "{}"}
        task_body = b"".join(
            (f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n').encode()
            for k, v in fields.items()) + f"--{boundary}--\r\n".encode()
        env = dict(os.environ, OV_DATA_DIR=str(work / "data"),
                   OV_OUTPUT_DIR=str(work / "out"), OV_ENGINE="builtin-cpu",
                   OV_FRONTEND_DIST=str(work / "no-frontend"))
        code = ("from concurrent.futures import Future; "
                "from app.pipeline import pipeline; "
                "pipeline.orch.submit = lambda *a, **k: Future(); "
                "import uvicorn; uvicorn.run('app.main:app', host='127.0.0.1', port=8021, log_level='error')")
        log = open(work / "server.log", "w", encoding="utf-8")
        proc = subprocess.Popen([sys.executable, "-c", code], cwd=args.root.resolve() / "backend",
                                env=env, stdout=log, stderr=log,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        base = "http://127.0.0.1:8021/api/"

        def get_system():
            start = time.perf_counter()
            with urlopen(base + "system", timeout=30) as response:
                json.load(response)
            return (time.perf_counter() - start) * 1000

        def post(endpoint, body):
            start = time.perf_counter()
            request = Request(base + endpoint, body,
                              {"Content-Type": f"multipart/form-data; boundary={boundary}"})
            with urlopen(request, timeout=120) as response:
                result = json.load(response)
            return (time.perf_counter() - start) * 1000, result

        try:
            for _ in range(100):
                try:
                    get_system()
                    break
                except OSError:
                    if proc.poll() is not None:
                        raise RuntimeError((work / "server.log").read_text())
                    time.sleep(0.1)
            else:
                raise RuntimeError("server startup timed out")
            for _ in range(3):
                get_system()
            for endpoint, body in [("tasks", task_body), ("sheet/parse", sheet_body)]:
                stop_probes = threading.Event()
                samples_lock = threading.Lock()
                latencies = []

                def probe():
                    while not stop_probes.is_set():
                        started = get_system()
                        with samples_lock:
                            latencies.append(started)
                        stop_probes.wait(0.01)

                with ThreadPoolExecutor(max_workers=5) as pool:
                    probes = [pool.submit(probe) for _ in range(4)]
                    time.sleep(0.02)
                    pending = pool.submit(post, endpoint, body)
                    try:
                        duration, result = pending.result()
                    finally:
                        stop_probes.set()
                    for probe_future in probes:
                        probe_future.result(timeout=30)
                latencies.sort()
                print(json.dumps({"root": str(args.root), "endpoint": endpoint,
                                  "post_ms": round(duration, 2), "samples": len(latencies),
                                  "system_p95_ms": round(latencies[math.ceil(len(latencies) * .95) - 1], 2),
                                  "system_max_ms": round(max(latencies), 2),
                                  "rows": len(result.get("rows", []))}, ensure_ascii=False), flush=True)
        finally:
            proc.terminate()
            proc.wait(timeout=10)
            log.close()


if __name__ == "__main__":
    main()
