"""One-page CPU OCR through the actual frozen Electron sidecar, with text extraction."""
from __future__ import annotations
import json
import os
from pathlib import Path
import queue
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
import sys

import pymupdf
import requests
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
ART = ROOT / "tests/electron/artifacts"
EXE = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "build/electron-sidecar/ov-backend/ov-backend.exe"
ART.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory(prefix="ov-frozen-ocr-") as isolated:
    base = Path(isolated)
    token = secrets.token_hex(32)
    env = {**os.environ, "OV_DESKTOP_TOKEN": token, "OV_DATA_DIR": str(base / "data"), "OV_OUTPUT_DIR": str(base / "outputs"), "OV_ENGINE": "cpu", "OV_RUNTIME_DIR": str(base / "no-user-runtimes"), "OV_FRONTEND_DIST": str(EXE.parent / "_internal/web"), "PYTHONUTF8": "1"}
    image = Image.new("RGB", (1400, 240), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype("C:/Windows/Fonts/arial.ttf", 72)
    draw.text((40, 70), "ELECTRON SIDECAR 12345", fill="black", font=font)
    sample = base / "cpu-ocr.png"
    image.save(sample)
    child = subprocess.Popen([str(EXE)], cwd=ROOT, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8")
    lines = queue.Queue()
    def drain():
        with (ART / "sidecar-ocr.log").open("w", encoding="utf-8") as log:
            for line in child.stdout:
                log.write(line)
                log.flush()
                lines.put(line)
    threading.Thread(target=drain, daemon=True).start()
    try:
        while True:
            line = lines.get(timeout=30)
            if line.startswith("OV_DESKTOP_READY "):
                ready = json.loads(line[17:])
                origin = "http://127.0.0.1:" + str(ready["port"])
                break
        headers = {"X-OV-Desktop-Token": token}
        with sample.open("rb") as stream:
            submitted = requests.post(origin + "/api/tasks", headers=headers, files={"files": (sample.name, stream, "image/png")}, data={"target": "image2pdf", "options": json.dumps({"output_dir": str(base / "outputs"), "output_format": "searchable", "dpi": 150})}, timeout=15)
        submitted.raise_for_status()
        tid = submitted.json()["task_id"]
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            response = requests.get(origin + "/api/tasks/" + tid, headers=headers, timeout=10)
            response.raise_for_status()
            task = response.json()
            if task["status"] in ("done", "error", "cancelled"):
                break
            time.sleep(0.15)
        assert task["status"] == "done", json.dumps(task, ensure_ascii=False)
        outputs = [path for path in Path(task["out_dir"]).rglob("*.pdf")]
        assert len(outputs) == 1 and outputs[0].is_relative_to(base)
        with pymupdf.open(outputs[0]) as pdf:
            assert len(pdf) == 1
            text = "".join(page.get_text() for page in pdf)
        assert "12345" in text and "SIDECAR" in text.upper(), repr(text)
        shutil.copy2(outputs[0], ART / "sidecar-ocr.pdf")
        result = {"success": True, "sidecar": str(EXE.relative_to(ROOT)), "origin": origin, "pages": 1, "text": text.strip(), "engine": "builtin-cpu", "isolatedData": True}
        (ART / "sidecar-ocr.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
        print(json.dumps(result, ensure_ascii=False))
    finally:
        if child.poll() is None:
            child.stdin.write("shutdown\n")
            child.stdin.flush()
            child.stdin.close()
            try:
                child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                subprocess.run(["taskkill", "/PID", str(child.pid), "/T", "/F"], check=False)
                child.wait(timeout=5)
        assert child.poll() is not None
