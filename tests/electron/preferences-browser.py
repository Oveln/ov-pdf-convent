"""Test real renderer storage bootstrap across dynamic ports with a browser bridge fixture.
This supplements unit tests; it does not claim Electron sandbox/IPC acceptance.
"""
from __future__ import annotations
import json
import os
from pathlib import Path
import queue
import secrets
import subprocess
import sys
import tempfile
import threading

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
ART = ROOT / "tests/electron/artifacts"


def launch_sidecar(data):
    token = secrets.token_hex(32)
    env = {**os.environ, "OV_DESKTOP_TOKEN": token, "OV_DATA_DIR": str(data), "OV_OUTPUT_DIR": str(data / "outputs"), "OV_FRONTEND_DIST": str(ROOT / "frontend/dist"), "PYTHONUTF8": "1"}
    child = subprocess.Popen([sys.executable, "-u", str(ROOT / "desktop/backend_server.py")], cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, text=True, encoding="utf-8")
    lines = queue.Queue()
    def drain():
        for line in child.stdout:
            lines.put(line)
    threading.Thread(target=drain, daemon=True).start()
    try:
        while True:
            line = lines.get(timeout=30)
            if line.startswith("OV_DESKTOP_READY "):
                ready = json.loads(line[17:])
                return child, "http://127.0.0.1:" + str(ready["port"]), token
    except Exception:
        child.kill()
        child.wait(timeout=5)
        raise


def stop(child):
    if child and child.poll() is None:
        child.communicate("shutdown\n", timeout=10)


with tempfile.TemporaryDirectory(prefix="ov-desktop-prefs-") as isolated:
    base = Path(isolated)
    saved = {"local": {}, "session": {}}
    origins = []
    children = []
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="msedge", headless=True)
            for phase in range(2):
                child, origin, token = launch_sidecar(base / "data")
                children.append(child)
                origins.append(origin)
                if phase == 1:
                    saved["warning"] = "桌面设置读取失败，原文件已保留。本次使用默认设置。"
                context = browser.new_context(extra_http_headers={"X-OV-Desktop-Token": token}, viewport={"width": 1440, "height": 900})
                context.add_init_script("window.savedPreferences = " + json.dumps(saved) + "; window.ovDesktop = { loadPreferences: () => window.savedPreferences, savePreferences: value => { if (new TextEncoder().encode(JSON.stringify(value)).length > 131072) throw Error('preference payload too large'); window.savedPreferences = value; return true }, pickFolder: async () => '', pickFile: async () => '', getInfo: async () => ({mode:'electron',dataDir:'test',logDir:'test',mainLogDir:'test'}) };")
                page = context.new_page()
                page.goto(origin + "/?nav=settings")
                page.wait_for_function("document.querySelector('#root').textContent.includes('设置')")
                if phase == 0:
                    page.evaluate("sessionStorage.setItem('ov.tab.large','x'.repeat(200000));localStorage.setItem('ov.dpi','400');localStorage.setItem('ov.theme','dark')")
                    saved = page.evaluate("window.savedPreferences")
                    assert saved["local"]["ov.dpi"] == "400"
                    assert saved["local"]["ov.theme"] == "dark"
                    assert saved["session"] == {}
                else:
                    assert page.evaluate("localStorage.getItem('ov.dpi')") == "400"
                    assert page.evaluate("localStorage.getItem('ov.theme')") == "dark"
                    assert page.evaluate("sessionStorage.getItem('ov.tab.large')") is None
                    assert page.evaluate("document.documentElement.classList.contains('dark')") is True
                    assert page.locator("body > [role=alert]").count() == 1
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth && document.documentElement.scrollHeight <= innerHeight") is True
                    page.get_by_role("button", name="关闭设置恢复提示").click()
                    assert page.locator("body > [role=alert]").count() == 0
                    page.evaluate("localStorage.removeItem('ov.dpi')")
                    assert "ov.dpi" not in page.evaluate("window.savedPreferences.local")
                context.close()
                stop(child)
            browser.close()
        assert origins[0] != origins[1]
        ART.mkdir(parents=True, exist_ok=True)
        result = {"success": True, "origins": origins, "checks": ["hydrate before mount", "synchronous ov mutations", "DPI/theme across different dynamic ports", "large session cache does not block local prefs", "theme DOM applied after hydration", "delete persisted"], "adapter": "browser bridge fixture; Electron native host not covered"}
        (ART / "preferences-browser.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(result, ensure_ascii=False))
    finally:
        for child in children:
            stop(child)
