# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec：OV 双层 PDF 转换器（onedir，免安装绿色文件夹）。"""
import os

from PyInstaller.utils.hooks import collect_data_files, collect_submodules, collect_dynamic_libs

SPEC_DIR = SPECPATH                                            # desktop/（PyInstaller 注入）
ROOT = os.path.dirname(SPEC_DIR)                                # 仓库根
BACKEND = os.path.join(ROOT, "backend")

datas = [
    (os.path.join(ROOT, "frontend", "dist"), "web"),            # 前端产物
]
datas += collect_data_files("rapidocr")                          # PP-OCRv6 模型 + config.yaml
datas += collect_dynamic_libs("onnxruntime")                     # ort 运行库
# 引擎包：内置包随包分发（runtimes/builtin-cpu/*）；GPU 包由用户另装到 data/runtimes
_RUNTIMES = os.path.join(BACKEND, "runtimes")
if os.path.isdir(_RUNTIMES):
    datas.append((_RUNTIMES, "runtimes"))
# 原生窗口（pywebview + Edge WebView2）：包内的 js/css 必须一起带上
try:
    datas += collect_data_files("webview")
except Exception:
    pass

hiddenimports = [
    "app.main",
    "app.api.routes",
    "app.pipeline",
    "app.bus",
    "app.metrics",
    "app.settings",
    "app.intake",
    "app.core.orient",
    "app.core.raster",
    "app.core.render",
    "app.core.searchable",
    "app.core.archive",
    "app.core.sheet",
    "app.core.catalog",
    "app.core.report",
    "app.core.ocr.base",
    "app.core.ocr.onnx_engine",
    "app.core.ocr.rapid_common",
    "app.core.ocr.factory",
    # 可插拔引擎宿主（adapter 走文件路径动态加载，这里只保证宿主自身模块齐全）
    "app.core.ocr.engine_pack.host",
    "app.core.ocr.engine_pack.registry",
    "app.core.ocr.engine_pack.manifest",
    "app.core.ocr.engine_pack.probe",
    "app.core.ocr.engine_pack.loader",
    "app.core.ocr.engine_pack.remote",
    "app.core.ocr.engine_pack.worker",
    "app.core.ocr.engine_pack.contract",
    # 版本号唯一来源（launcher --version / --diagnose、/api/system 都要用）
    "app.version",
    # 原生窗口；打包不全时启动器会自动降级到 Edge/Chrome 应用窗口，不会崩
    "webview",
    "webview.platforms.edgechromium",
    "webview.platforms.winforms",
    "webview.util",
    "clr_loader",
    "pythonnet",
    # uvicorn 打包必备（官方已知项）
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "pystray",
] + collect_submodules("rapidocr") + collect_submodules("pystray")

a = Analysis(
    [os.path.join(SPEC_DIR, "launcher.py")],
    pathex=[BACKEND],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "pymupdf.layout",  # 可选版面分析扩展：导入时拉起多进程，冻结环境会卡死；本软件不用它
        "torch", "tkinter", "matplotlib", "pytest", "pip", "setuptools",
        "IPython", "jupyter",
    ],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="OV双层PDF转换器",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=os.path.join(SPEC_DIR, "icon.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="OV双层PDF转换器",
)
