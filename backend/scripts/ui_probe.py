"""用 Edge 应用窗口 + CDP 驱动前端做一次真实点击（预览按钮），并截图。

用法：
    python scripts/ui_probe.py http://127.0.0.1:8016 "D:\\...\\扫描A" docs/img/10-convert-preview.png

只依赖标准库 + websockets（venv 已装）。用于验收：点「预览」后清单里的状态列是否变成
「待处理 / 覆盖 / 跳过（已存在）」，输出列是否与 `/api/tasks/preview` 一致。
"""
from __future__ import annotations

import asyncio
import base64
import json
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

import websockets

EDGE = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]


def edge_path() -> str:
    for p in EDGE:
        if Path(p).is_file():
            return p
    raise SystemExit("未找到 msedge.exe")


def http_json(url: str):
    with urllib.request.urlopen(url, timeout=5) as r:
        return json.loads(r.read().decode("utf-8"))


async def wait_target(port: int, timeout: float = 25.0) -> dict:
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            for t in http_json(f"http://127.0.0.1:{port}/json/list"):
                if t.get("type") == "page" and "127.0.0.1" in t.get("url", ""):
                    return t
        except Exception:
            pass
        await asyncio.sleep(0.4)
    raise SystemExit("CDP 目标页未就绪")


class CDP:
    def __init__(self, ws):
        self.ws = ws
        self.seq = 0

    async def call(self, method: str, **params):
        self.seq += 1
        mid = self.seq
        await self.ws.send(json.dumps({"id": mid, "method": method, "params": params}))
        while True:
            msg = json.loads(await self.ws.recv())
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})

    async def js(self, expr: str):
        r = await self.call(
            "Runtime.evaluate",
            expression=expr,
            returnByValue=True,
            awaitPromise=True,
        )
        return r.get("result", {}).get("value")


async def main() -> int:
    base = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8016"
    folder = sys.argv[2] if len(sys.argv) > 2 else ""
    out = sys.argv[3] if len(sys.argv) > 3 else "docs/img/10-convert-preview.png"
    port = 9333

    url = f"{base}/?nav={__import__('os').environ.get('OV_NAV') or 'convert'}"
    if folder:
        url += "&folder=" + urllib.parse.quote(folder)
    profile = Path(tempfile.mkdtemp(prefix="ov-cdp-"))
    args = [
        edge_path(),
        f"--remote-debugging-port={port}",
        f"--user-data-dir={profile}",
        "--no-first-run",
        "--disable-features=msEdgeFirstRunExperience",
        "--window-size=1440,900",
        f"--app={url}",
    ]
    proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        target = await wait_target(port)
        async with websockets.connect(target["webSocketDebuggerUrl"], max_size=64 * 1024 * 1024) as ws:
            cdp = CDP(ws)
            await cdp.call("Page.enable")
            await cdp.call("Runtime.enable")
            for _ in range(60):
                ready = await cdp.js("!!document.querySelector('table.dt')")
                if ready:
                    break
                await asyncio.sleep(0.5)
            await asyncio.sleep(1.5)

            before = await cdp.js(
                "Array.from(document.querySelectorAll('table.dt tbody tr')).slice(0,3)"
                ".map(tr => Array.from(tr.children).map(td => td.innerText.trim()).join(' | ')).join('\\n')"
            )
            print("--- 点预览前 ---")
            print(before)

            clicked = await cdp.js(
                "(() => { const b = Array.from(document.querySelectorAll('button'))"
                ".find(x => x.innerText.trim() === '预览'); if (!b) return 'no-button';"
                " b.click(); return 'clicked'; })()"
            )
            print("preview:", clicked)
            await asyncio.sleep(3.0)

            after = await cdp.js(
                "Array.from(document.querySelectorAll('table.dt tbody tr')).slice(0,3)"
                ".map(tr => Array.from(tr.children).map(td => td.innerText.trim()).join(' | ')).join('\\n')"
            )
            print("--- 点预览后 ---")
            print(after)
            toast = await cdp.js(
                "Array.from(document.querySelectorAll('[data-sonner-toast]'))"
                ".map(n => n.innerText.trim()).join(' / ')"
            )
            print("toast:", toast)

            shot = await cdp.call("Page.captureScreenshot", format="png")
            Path(out).parent.mkdir(parents=True, exist_ok=True)
            Path(out).write_bytes(base64.b64decode(shot["data"]))
            print("saved", out)

            # 可选的开关切换：OV_TOGGLE="覆盖,跳过已存在" → 逐个点掉/点上，再看一次预览
            toggles = [s.strip() for s in (__import__("os").environ.get("OV_TOGGLE") or "").split(",") if s.strip()]
            if toggles:
                for label in toggles:
                    r = await cdp.js(
                        "(() => { const l = Array.from(document.querySelectorAll('label'))"
                        f".find(x => x.innerText.trim() === {json.dumps(label)});"
                        " if (!l) return 'missing'; const cb = l.querySelector('input[type=checkbox]');"
                        " cb.click(); return cb.checked; })()"
                    )
                    print(f"toggle {label}: {r}")
                await asyncio.sleep(0.6)
                await cdp.js(
                    "(() => { const b = Array.from(document.querySelectorAll('button'))"
                    ".find(x => x.innerText.trim() === '预览'); b && b.click(); })()"
                )
                await asyncio.sleep(3.0)
                toggled = await cdp.js(
                    "Array.from(document.querySelectorAll('table.dt tbody tr')).slice(0,3)"
                    ".map(tr => Array.from(tr.children).map(td => td.innerText.trim()).join(' | ')).join('\\n')"
                )
                print("--- 切换开关后再预览 ---")
                print(toggled)
                shot = await cdp.call("Page.captureScreenshot", format="png")
                alt = str(Path(out).with_name(Path(out).stem + "-skip" + Path(out).suffix))
                Path(alt).write_bytes(base64.b64decode(shot["data"]))
                print("saved", alt)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
