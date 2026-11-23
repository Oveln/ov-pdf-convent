# -*- mode: python ; coding: utf-8 -*-
"""Independent Electron sidecar; never writes the legacy release directories."""
import os
import sys
from PyInstaller.utils.hooks import collect_data_files, collect_submodules, collect_dynamic_libs

ROOT = os.path.dirname(SPECPATH)
BACKEND = os.path.join(ROOT, "backend")
# collect_submodules must see backend before Analysis applies its pathex.
sys.path.insert(0, BACKEND)
datas = [(os.path.join(ROOT, "frontend", "dist"), "web")]
datas += collect_data_files("rapidocr")
datas += collect_dynamic_libs("onnxruntime")
runtimes = os.path.join(BACKEND, "runtimes")
if os.path.isdir(runtimes):
    datas.append((runtimes, "runtimes"))
hiddenimports = collect_submodules("app") + collect_submodules("rapidocr") + [
    "uvicorn.logging", "uvicorn.loops.auto", "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets.auto", "uvicorn.lifespan.on", "psutil",
]
a = Analysis([os.path.join(SPECPATH, "backend_server.py")], pathex=[BACKEND], binaries=[], datas=datas, hiddenimports=hiddenimports, excludes=["pymupdf.layout", "torch", "tkinter", "matplotlib", "pytest", "pip", "setuptools", "IPython", "jupyter", "webview", "pystray"], noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="ov-backend", debug=False, bootloader_ignore_signals=False, strip=False, upx=False, console=True, icon=os.path.join(ROOT, "desktop", "icon.ico"))
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="ov-backend")
