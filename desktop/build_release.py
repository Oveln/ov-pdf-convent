#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""一键构建交付包（Windows 安装包 + 免安装绿色版 + 绿色版压缩包）。

交付包按「编译产物」对待：任何时候都可以从源码重新生成，输出统一落到 ``release/``
（已加进 ``.gitignore``，不入库）。

用法::

    # 推荐用后端虚拟环境运行（里面已装 PyInstaller）
    backend\\.venv\\Scripts\\python.exe desktop\\build_release.py

    # 完整四步：前端 → 应用包 → 绿色版 zip → 安装包
    python desktop/build_release.py

    # 只重建应用包 + zip（前端 dist 已是最新时）
    python desktop/build_release.py --skip-frontend

    # 只打安装包（应用包已构建好时）
    python desktop/build_release.py --skip-frontend --skip-app

    # 只构建绿色版，不装 Inno Setup 的机器也能用
    python desktop/build_release.py --skip-installer

产物（版本号取自 ``desktop/setup.iss`` 的 ``MyAppVersion``，且必须与
``backend/app/version.py`` 的 ``APP_VERSION`` 一致，构建前会交叉校验）::

    release/installer/OV双层PDF转换器_Setup_<版本>.exe    Inno Setup 安装包
    release/green/OV双层PDF转换器/                        PyInstaller onedir 绿色版目录
    release/green/OV双层PDF转换器_<版本>.zip              整个绿色版目录的压缩包（可直接分发）
    release/README.md                                     交付说明

绿色版根目录（exe 同级）会放入 ``使用说明-先读我.txt``：模板是 ``desktop/使用说明-先读我.txt``，
构建前校验编码与关键内容，随后随 zip 和安装包一起分发。

构建中间产物统一放 ``build/pyinstaller/``（PyInstaller workpath + 构建缓存），可留可删。
``release/README.md`` 由 ``desktop/README-release.md`` 模板 + 本次构建的真实版本/大小/时间生成。
任何一步失败都会立即以非零退出码结束，绝不静默产出半成品。
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from datetime import datetime
from pathlib import Path

# ------------------------------------------------------------------ 路径常量
DESKTOP = Path(__file__).resolve().parent                     # desktop/
ROOT = DESKTOP.parent                                        # 仓库根
SETUP_ISS = DESKTOP / "setup.iss"
SPEC_FILE = DESKTOP / "ov-pdf-convert.spec"
FRONTEND = ROOT / "frontend"

RELEASE = ROOT / "release"
GREEN = RELEASE / "green"
INSTALLER = RELEASE / "installer"
BUILD = ROOT / "build"
WORKPATH = BUILD / "pyinstaller"
PYI_CACHE = WORKPATH / "cache"

# 交付说明：模板随源码入库，构建时把版本/大小/时间渲染成 release/README.md
README_TEMPLATE = DESKTOP / "README-release.md"
RELEASE_README = RELEASE / "README.md"

# 版本号第二来源（程序内显示）：必须与 setup.iss 的 MyAppVersion 一致，构建前交叉校验
VERSION_PY = ROOT / "backend" / "app" / "version.py"

# 首次使用说明：模板随源码入库，构建时复制到绿色版根目录（exe 同级）→ 随 zip/安装包分发
GUIDE_TEMPLATE = DESKTOP / "使用说明-先读我.txt"
GUIDE_NAME = "使用说明-先读我.txt"
GUIDE_REQUIRED_MARKERS = (
    "怎么打开",
    "第一步做什么",
    "结果在哪里",
    "打不开",
    "版本与更新",
    "不要只把",
    "_internal",
    "整个文件夹",
)

# 安装前必读（InfoBeforeFile，嵌入安装包；必须 UTF-8 with BOM，否则中文按 ANSI 解析会乱码）
INFO_BEFORE_NAME = "安装前必读.txt"
INFO_BEFORE_TEMPLATE = DESKTOP / INFO_BEFORE_NAME

# 简体中文语言文件（[Languages] 的相对路径以 .iss 所在目录为基准）
ISL_FILE = DESKTOP / "languages" / "ChineseSimplified.isl"

# 交付目录/更新/回退说明：构建时复制到绿色版根目录，用户与技术支持可在包内直接查阅
DELIVERY_DOC = ROOT / "docs" / "交付" / "交付包目录说明.md"
DELIVERY_DOC_NAME = "交付包目录说明.md"

TOTAL_STEPS = 4
_STARTED = time.time()


# ------------------------------------------------------------------ 输出
def _utf8_stdout() -> None:
    """保证中文在重定向到文件/管道时也不乱码（Windows 默认 ANSI 代码页会乱码）。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001 - 老环境/被替换的流
            pass


def _section(title: str) -> None:
    print(flush=True)
    print("=" * 72, flush=True)
    print(title, flush=True)
    print("=" * 72, flush=True)


def step(num: int, title: str) -> None:
    _section(f"[{num}/{TOTAL_STEPS}] {title}")


def info(msg: str) -> None:
    print(f"  {msg}", flush=True)


def ok(msg: str) -> None:
    print(f"  [OK] {msg}", flush=True)


def warn(msg: str) -> None:
    print(f"  [注意] {msg}", flush=True)


def fmt_size(num: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if num < 1024 or unit == "GB":
            return f"{int(num)} B" if unit == "B" else f"{num:.1f} {unit}"
        num /= 1024.0
    return f"{num:.1f} GB"


def fmt_mtime(path: Path) -> str:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
    except OSError:
        return "?"


def fmt_elapsed(seconds: float) -> str:
    if seconds < 60:
        return f"{seconds:.1f} 秒"
    return f"{int(seconds // 60)} 分 {seconds % 60:.0f} 秒"


class BuildError(RuntimeError):
    """构建失败：main() 捕获后打印中文原因并以退出码 1 结束。"""

    def __init__(self, message: str, output: str = "") -> None:
        super().__init__(message)
        self.output = output  # 子命令完整输出（仅内存里保留，便于上层做特征判断）


def fail(msg: str) -> None:
    raise BuildError(msg)


# ------------------------------------------------------------------ 通用命令
def build_env() -> dict:
    """子进程环境：UTF-8 输出 + PyInstaller 缓存放 build/ 下（不污染用户目录，CI/沙箱友好）。"""
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    env["PYINSTALLER_CONFIG_DIR"] = str(PYI_CACHE)
    return env


def run(cmd: list[str], cwd: Path | None = None, capture: bool = False) -> None:
    """执行命令；失败抛 BuildError。capture=True 时用智能解码回显（Inno Setup 输出编码不确定）。"""
    printable = subprocess.list2cmdline([str(c) for c in cmd])
    info(f"执行：{printable}")
    t0 = time.time()
    try:
        if capture:
            proc = subprocess.run(
                [str(c) for c in cmd],
                cwd=str(cwd) if cwd else None,
                env=build_env(),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )
            output = _decode(proc.stdout or b"")
            for line in output.splitlines():
                print(f"    | {line}", flush=True)
        else:
            proc = subprocess.run(
                [str(c) for c in cmd],
                cwd=str(cwd) if cwd else None,
                env=build_env(),
            )
            output = ""
    except FileNotFoundError:
        fail(f"找不到可执行文件：{cmd[0]}")
    except OSError as exc:
        fail(f"无法启动命令 {cmd[0]}：{exc}")
    elapsed = time.time() - t0
    if proc.returncode != 0:
        detail = f"\n{output.strip()[-2000:]}" if output.strip() else ""
        raise BuildError(f"命令失败（退出码 {proc.returncode}，耗时 {fmt_elapsed(elapsed)}）：{printable}{detail}", output)
    info(f"完成，耗时 {fmt_elapsed(elapsed)}")


def _decode(raw: bytes) -> str:
    """原生程序输出编码不确定：UTF-8 优先，失败退回 GBK，再不行替换乱码。"""
    for enc in ("utf-8", "gbk"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


# ------------------------------------------------------------------ 版本 / 探测
def read_iss_defines() -> dict:
    """从 setup.iss 读 #define：版本号 / 应用名 / 可执行文件名以该文件为唯一来源。"""
    if not SETUP_ISS.is_file():
        fail(f"找不到安装脚本：{SETUP_ISS}")
    raw = SETUP_ISS.read_bytes()
    if not raw.startswith(b"\xef\xbb\xbf"):
        fail(
            f"desktop/setup.iss 不是 UTF-8 with BOM：{SETUP_ISS}\n"
            "  Inno Setup 会把没有 BOM 的脚本按 ANSI（本机代码页）解析，中文字符串会乱码或编译异常。\n"
            "  处理：用编辑器「另存为 → UTF-8 with BOM」保存后重试。"
        )
    text = raw.decode("utf-8-sig")
    defines = dict(re.findall(r'^\s*#define\s+(\w+)\s+"([^"]*)"', text, re.MULTILINE))
    missing = [k for k in ("MyAppName", "MyAppVersion", "MyAppExeName") if not defines.get(k)]
    if missing:
        fail(f"desktop/setup.iss 缺少定义：{', '.join(missing)}（期望形如 #define MyAppVersion \"1.0.0\"）")
    return defines


def check_delivery_sources() -> None:
    """构建前置校验：与中文显示相关的源文件必须是 UTF-8 with BOM，且安装脚本配置齐全。

    原因：Inno Setup 编译器与 InfoBeforeFile 的 txt 在不带 BOM 时会按 ANSI（中文机器为
    GBK/936）解析，UTF-8 中文要么乱码、要么直接编译报错；.isl 语言文件同理。
    """
    targets = (
        ("安装脚本", SETUP_ISS),
        ("安装前必读", INFO_BEFORE_TEMPLATE),
        ("首次使用说明", GUIDE_TEMPLATE),
        ("简体中文语言文件", ISL_FILE),
    )
    for label, path in targets:
        if not path.is_file():
            fail(
                f"找不到{label}：{path}\n"
                "  该文件是交付包中文体验的必需文件，请从仓库恢复后重试。"
            )
        if not path.read_bytes().startswith(b"\xef\xbb\xbf"):
            fail(
                f"{label}不是 UTF-8 with BOM：{path}\n"
                "  Inno Setup / 记事本会把无 BOM 文件按 ANSI（本机代码页）解析，中文会成乱码。\n"
                "  处理：用编辑器「另存为 → UTF-8 with BOM」保存后重试。"
            )

    isl_text = ISL_FILE.read_text(encoding="utf-8-sig")
    for marker in ("[LangOptions]", "LanguageName="):
        if marker not in isl_text:
            fail(f"简体中文语言文件内容不完整，缺少 {marker}：{ISL_FILE}")

    iss_text = SETUP_ISS.read_text(encoding="utf-8-sig")
    if not re.search(r"^\[Languages\]\s*$", iss_text, re.MULTILINE):
        fail("desktop/setup.iss 缺少 [Languages] 段：安装向导会退回英文界面。")
    if "ChineseSimplified.isl" not in iss_text:
        fail("desktop/setup.iss 的 [Languages] 没有引用 ChineseSimplified.isl：简体中文向导会失效。")
    match = re.search(r"^InfoBeforeFile\s*=\s*(.+?)\s*$", iss_text, re.MULTILINE)
    if not match:
        fail(f"desktop/setup.iss 缺少 InfoBeforeFile={INFO_BEFORE_NAME}（安装前必读页）。")
    declared = match.group(1).strip().replace("/", "\\")
    if declared != INFO_BEFORE_NAME:
        fail(
            f"desktop/setup.iss 的 InfoBeforeFile={declared} 与构建脚本预期"
            f"「{INFO_BEFORE_NAME}」不一致（相对路径以 desktop/ 为基准）。"
        )
    if not DELIVERY_DOC.is_file():
        fail(f"找不到交付目录说明：{DELIVERY_DOC}\n  构建时会把它复制到绿色版根目录（随包分发）。")
    ok("中文交付源文件校验通过：setup.iss / 安装前必读 / 使用说明 / 简体中文语言文件 均为 UTF-8 BOM")


def read_app_version() -> tuple[str, str]:
    """从 backend/app/version.py 读 APP_VERSION / BUILD_CHANNEL（正则解析，不 import 执行）。"""
    if not VERSION_PY.is_file():
        fail(
            f"找不到版本文件：{VERSION_PY}\n"
            '  该文件是程序内版本号的唯一来源（APP_VERSION = "x.y.z"），请从仓库恢复后重试。'
        )
    text = VERSION_PY.read_text(encoding="utf-8-sig")
    match = re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', text, re.MULTILINE)
    if not match:
        fail(
            f"{VERSION_PY} 里找不到 `APP_VERSION = \"x.y.z\"`。\n"
            '  请写成一行：APP_VERSION = "1.1.0"（版本号必须带引号）'
        )
    channel = re.search(r'^BUILD_CHANNEL\s*=\s*"([^"]*)"', text, re.MULTILINE)
    return match.group(1).strip(), (channel.group(1).strip() if channel else "")


def check_version_consistency(defines: dict) -> tuple[str, str]:
    """构建前置校验：安装包版本（setup.iss）与程序内版本（version.py）必须一致。"""
    iss_version = defines["MyAppVersion"]
    app_version, channel = read_app_version()
    if iss_version != app_version:
        fail(
            "版本号不一致，已停止构建（避免安装包叫一个版本、程序里却显示另一个版本）：\n"
            f'  - desktop/setup.iss        #define MyAppVersion = "{iss_version}"\n'
            f'  - backend/app/version.py   APP_VERSION      = "{app_version}"\n'
            "修复：把这两处改成同一个版本号后重跑。\n"
            "  版本号只有这两个来源：setup.iss 决定安装包与产物文件名；version.py 决定界面、"
            "--version、--diagnose 与 /api/system 的显示。"
        )
    if not re.fullmatch(r"\d+\.\d+\.\d+(?:\.\d+)?", iss_version):
        fail(
            f'版本号格式不正确："{iss_version}"。\n'
            "  请使用 1.1.0 这样的三段数字（Windows 文件版本资源只接受数字与点）；"
            "预发布标记请放到 backend/app/version.py 的 BUILD_CHANNEL。"
        )
    return app_version, channel


def find_pnpm() -> str:
    """探测 pnpm：优先 PATH，其次常见安装位置（npm 全局 / corepack / 独立安装）。"""
    found = shutil.which("pnpm")
    if found:
        return found
    home = Path.home()
    local = Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
    roaming = Path(os.environ.get("APPDATA", home / "AppData" / "Roaming"))
    candidates = [
        roaming / "npm" / "pnpm.cmd",
        local / "pnpm" / "pnpm.exe",
        local / "pi-node" / "current" / "pnpm.cmd",
        local / "pi-node" / "current" / "pnpm.exe",
        home / ".local" / "share" / "pnpm" / "pnpm",
    ]
    for cand in candidates:
        if cand.is_file():
            return str(cand)
    fail(
        "未找到 pnpm。请先安装 Node.js 18+ 并执行 `corepack enable pnpm`（或 `npm i -g pnpm`），"
        "或把 pnpm 所在目录加入 PATH；前端已构建好时可加 --skip-frontend 跳过此步。"
    )
    return ""  # 不会执行到，仅让类型检查满意


def find_iscc() -> str:
    """探测 Inno Setup 6 的 ISCC.exe：环境变量 → PATH → 常见安装目录。"""
    env_hint = os.environ.get("ISCC")
    if env_hint and Path(env_hint).is_file():
        return env_hint
    for name in ("ISCC", "iscc"):
        found = shutil.which(name)
        if found:
            return found
    local = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    candidates = [
        local / "Programs" / "Inno Setup 6" / "ISCC.exe",
        Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"),
        Path(r"C:\Program Files\Inno Setup 6\ISCC.exe"),
    ]
    for cand in candidates:
        if cand.is_file():
            return str(cand)
    fail(
        "未找到 Inno Setup 6 的 ISCC.exe。安装方式：winget install JRSoftware.InnoSetup"
        "（或到 jrsoftware.org 下载），装好后重跑；只想出绿色版可加 --skip-installer。"
    )
    return ""  # 不会执行到


def pick_build_python() -> tuple[Path, str]:
    """挑一个装了 PyInstaller 的 Python：优先后端虚拟环境，其次当前解释器。"""
    candidates = [
        ROOT / "backend" / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python"),
        Path(sys.executable),
    ]
    seen: set[str] = set()
    for cand in candidates:
        key = str(cand).lower()
        if key in seen or not cand.is_file():
            continue
        seen.add(key)
        try:
            proc = subprocess.run(
                [str(cand), "-c", "import PyInstaller; print(PyInstaller.__version__)"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=build_env(),
            )
        except OSError:
            continue
        if proc.returncode == 0:
            return cand, (proc.stdout or "").strip() or "?"
    fail(
        "找不到可用的 PyInstaller。请在 backend 目录执行 `uv sync`（或 "
        "`uv pip install pyinstaller`）后重试，或直接用 backend\\.venv\\Scripts\\python.exe 运行本脚本。"
    )
    return Path(sys.executable), ""  # 不会执行到


# ------------------------------------------------------------------ 步骤 1：前端
def step_frontend() -> None:
    step(1, "构建前端（pnpm install / pnpm build → frontend/dist）")
    if not (FRONTEND / "package.json").is_file():
        fail(f"找不到前端工程：{FRONTEND / 'package.json'}")
    pnpm = find_pnpm()
    info(f"pnpm：{pnpm}")
    if not (FRONTEND / "node_modules").is_dir():
        warn("frontend/node_modules 不存在，先安装依赖")
        run([pnpm, "install", "--frozen-lockfile"], cwd=FRONTEND)
    else:
        info("frontend/node_modules 已存在，跳过 pnpm install")
    try:
        # 这里捕获输出：仅用于识别受限环境的 spawn EPERM，正常情况下结束时会完整回显
        run([pnpm, "build"], cwd=FRONTEND, capture=True)
    except BuildError as exc:
        # 受限环境（DSH 沙箱 / 部分安全软件）会禁止 Node 用管道 stdio 创建子进程，
        # Vite 默认的 JS 配置加载会 exec("net use") 探测网络盘，于是抛 spawn EPERM。
        if "spawn EPERM" not in f"{exc}\n{exc.output}":
            raise
        warn(
            "检测到 spawn EPERM（当前环境禁止 Node 创建管道子进程），不是源码问题；"
            "自动改用 native 配置加载重试：pnpm run build:native"
        )
        try:
            run([pnpm, "run", "build:native"], cwd=FRONTEND, capture=True)
        except BuildError as retry:
            fail(
                "前端构建失败：当前环境禁止 Node 创建管道子进程（spawn EPERM，常见于受限沙箱/安全软件），"
                "且自动回退 `pnpm run build:native` 也失败了。\n"
                "  受限环境将自动改用 native 配置加载（实验性），无需手工处理；"
                "若仍失败，请换普通终端重跑，或加 --skip-frontend 复用已构建好的 frontend/dist。\n"
                f"  native 重试输出（末尾）：\n{(retry.output or '').strip()[-1500:]}"
            )

    index = FRONTEND / "dist" / "index.html"
    if not index.is_file():
        fail(f"前端构建结束，但 {index} 不存在（检查 pnpm build 是否真的产出 dist/）")
    js_files = sorted(p.name for p in (FRONTEND / "dist" / "assets").glob("*.js")) if (FRONTEND / "dist" / "assets").is_dir() else []
    if not js_files:
        fail(f"前端构建结束，但 {FRONTEND / 'dist' / 'assets'} 下没有 JS 产物（界面会白屏）")
    files = [f for f in (FRONTEND / "dist").rglob("*") if f.is_file()]
    ok(f"frontend/dist 就绪：{fmt_size(sum(f.stat().st_size for f in files))}，{len(files)} 个文件，{fmt_mtime(index)}")
    shown = "、".join(js_files[:3]) + (" …" if len(js_files) > 3 else "")
    ok(f"前端 JS 产物：{shown}（共 {len(js_files)} 个）")


# ------------------------------------------------------------------ 步骤 2：应用包
def step_app(defines: dict) -> Path:
    step(2, "构建应用包（PyInstaller onedir → release/green/）")
    python, pyi_version = pick_build_python()
    info(f"Python：{python}")
    info(f"PyInstaller：{pyi_version}")
    if not SPEC_FILE.is_file():
        fail(f"找不到 PyInstaller spec：{SPEC_FILE}")

    app_name = defines["MyAppName"]
    exe_path = GREEN / app_name / defines["MyAppExeName"]

    GREEN.mkdir(parents=True, exist_ok=True)
    WORKPATH.mkdir(parents=True, exist_ok=True)
    info(f"distpath：{GREEN}")
    info(f"workpath：{WORKPATH}")
    run(
        [
            str(python),
            "-m",
            "PyInstaller",
            "--clean",
            "--noconfirm",
            "--distpath",
            str(GREEN),
            "--workpath",
            str(WORKPATH),
            str(SPEC_FILE),
        ],
        cwd=ROOT,
    )

    app_dir = GREEN / app_name
    if not exe_path.is_file():
        fail(f"PyInstaller 已完成，但没找到 {exe_path}")
    if not (app_dir / "_internal").is_dir():
        fail(f"绿色版缺少 _internal 目录：{app_dir / '_internal'}")
    web_index = app_dir / "_internal" / "web" / "index.html"
    if not web_index.is_file():
        fail(f"前端资源没有进包：{web_index} 不存在（检查 spec 的 datas 是否指向 frontend/dist）")
    files = [f for f in app_dir.rglob("*") if f.is_file()]
    ok(f"应用包就绪：{exe_path}")
    ok(f"目录大小：{fmt_size(sum(f.stat().st_size for f in files))}，{len(files)} 个文件，{fmt_mtime(exe_path)}")
    # PyInstaller 完成后立刻清一次运行残留：避免「构建已产出目录、但还没走到打包步骤」时中断残留
    clean_green_runtime(app_dir)
    return exe_path


# ------------------------------------------------------------------ 步骤 3：绿色版 zip
RUNTIME_DIRS = ("logs", "data")


def clean_green_runtime(app_dir: Path) -> None:
    """删掉冒烟/试运行在绿色版目录里留下的 logs/、data/，保证交付目录是「首次运行前」状态。"""
    removed = [name for name in RUNTIME_DIRS if (app_dir / name).exists()]
    for name in removed:
        target = app_dir / name
        try:
            shutil.rmtree(target)
        except OSError as exc:
            fail(f"清理 {target} 失败：{exc}（是否还有绿色版程序在运行？先关闭再重试）")
    if removed:
        warn(f"已清理绿色版目录里的运行残留：{', '.join(removed)}（交付目录须为首次运行前状态）")
    else:
        info("绿色版目录干净（无 logs/、data/ 运行残留）")


def assert_green_runtime_clean(app_dir: Path) -> None:
    dirty = [name for name in RUNTIME_DIRS if (app_dir / name).exists()]
    if dirty:
        fail(
            f"绿色版目录含运行残留 {'、'.join(dirty)}，安装包（Source 为绿色版全目录）会一并打包；"
            "请先删除它们再重试"
        )


def read_user_guide() -> str:
    """读取并校验首次使用说明模板：UTF-8 编码 + 关键内容齐全。"""
    if not GUIDE_TEMPLATE.is_file():
        fail(
            f"找不到首次使用说明模板：{GUIDE_TEMPLATE}\n"
            "  该文件会复制到绿色版根目录（与 exe 同级）并随 zip/安装包分发，请从仓库恢复后重试。"
        )
    try:
        text = GUIDE_TEMPLATE.read_bytes().decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        fail(f"首次使用说明不是 UTF-8 编码：{GUIDE_TEMPLATE}（{exc}）\n  请用 UTF-8 重新保存后重试。")
    if "\ufffd" in text:
        fail(f"首次使用说明里有乱码字符（U+FFFD）：{GUIDE_TEMPLATE}，请用 UTF-8 重新保存后重试。")
    missing = [m for m in GUIDE_REQUIRED_MARKERS if m not in text]
    if missing:
        fail(
            "首次使用说明内容不完整，缺少这些关键内容：" + "、".join(missing) + "\n"
            f"  文件：{GUIDE_TEMPLATE}\n"
            "  指南面向非技术档案用户，必须覆盖：怎么打开、第一步做什么、结果在哪里、"
            "打不开怎么办、版本与更新、不要只拷 exe（_internal）、整个文件夹使用。"
        )
    return text


def install_user_guide(app_dir: Path) -> Path:
    """把首次使用说明复制到绿色版根目录（与 exe 同级），zip 与安装包都会自动带上。"""
    text = read_user_guide()
    dest = app_dir / GUIDE_NAME
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        # 带 BOM：旧版记事本也能正确识别中文，避免用户看到乱码
        dest.write_bytes(text.encode("utf-8-sig"))
    except OSError as exc:
        fail(f"写入首次使用说明失败：{dest}：{exc}（是否还有程序在运行、占用该目录？）")
    raw = dest.read_bytes()
    if not raw.startswith(b"\xef\xbb\xbf"):
        fail(f"首次使用说明写入后缺少 UTF-8 BOM：{dest}")
    ok(f"首次使用说明就绪：{dest.relative_to(ROOT)}（{fmt_size(len(raw))}）")
    return dest


def install_delivery_doc(app_dir: Path) -> Path:
    """把交付目录/更新/回退说明复制到绿色版根目录，用户与技术支持在包内即可查阅。"""
    if not DELIVERY_DOC.is_file():
        fail(f"找不到交付目录说明：{DELIVERY_DOC}（构建时会复制到绿色版根目录）")
    dest = app_dir / DELIVERY_DOC_NAME
    try:
        text = DELIVERY_DOC.read_text(encoding="utf-8-sig")
        dest.write_bytes(text.encode("utf-8-sig"))  # 带 BOM：旧版记事本打开中文不乱码
    except OSError as exc:
        fail(f"写入交付目录说明失败：{dest}：{exc}（是否还有程序在运行、占用该目录？）")
    ok(f"交付目录说明就绪：{dest.relative_to(ROOT)}（{fmt_size(dest.stat().st_size)}）")
    return dest


def step_zip(defines: dict) -> Path:
    step(3, "打包绿色版 zip（整个目录 → release/green/*.zip）")
    app_name = defines["MyAppName"]
    version = defines["MyAppVersion"]
    src = GREEN / app_name
    if not src.is_dir():
        fail(f"绿色版目录不存在：{src}（先构建应用包，或去掉 --skip-app）")

    clean_green_runtime(src)  # 冒烟产物决不能进 zip / 安装包
    install_user_guide(src)  # 首次使用说明放进绿色版根目录（exe 同级），随 zip / 安装包分发
    install_delivery_doc(src)  # 目录/升级/回退说明：用户与技术支持可在包内直接查
    zip_path = GREEN / f"{app_name}_{version}.zip"
    tmp_path = zip_path.with_name(zip_path.name + ".tmp")
    files = sorted(f for f in src.rglob("*") if f.is_file())
    total = sum(f.stat().st_size for f in files)
    info(f"待压缩：{len(files)} 个文件，{fmt_size(total)} → {zip_path.name}")

    t0 = time.time()
    written = 0
    try:
        with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as zf:
            for i, file in enumerate(files, 1):
                # 压缩包内保留顶层目录名：解压即得「OV双层PDF转换器/」，不会散一地
                zf.write(file, arcname=(Path(app_name) / file.relative_to(src)).as_posix())
                written += file.stat().st_size
                if i % 200 == 0 or i == len(files):
                    print(f"    ... {i}/{len(files)} 个文件（{fmt_size(written)}）", flush=True)
        tmp_path.replace(zip_path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    elapsed = time.time() - t0
    ok(f"压缩包就绪：{zip_path}")
    ok(f"压缩包大小：{fmt_size(zip_path.stat().st_size)}（{fmt_elapsed(elapsed)}），{fmt_mtime(zip_path)}")

    # 回读校验：交付包必须「解压即用」——顶层目录正确、含使用说明、无运行残留
    try:
        with zipfile.ZipFile(zip_path) as zf:
            names = zf.namelist()
    except OSError as exc:
        fail(f"压缩包已生成但无法回读校验：{zip_path}：{exc}")
    required = (f"{app_name}/{GUIDE_NAME}", f"{app_name}/{DELIVERY_DOC_NAME}")
    missing = [entry for entry in required if entry not in names]
    if missing:
        fail(
            "压缩包内缺少交付必需文件：" + "、".join(missing) + "\n"
            "  使用说明与交付目录说明应在打包前复制到绿色版根目录（见 install_user_guide / install_delivery_doc）。"
        )
    leftover = [n for n in names if n.startswith(f"{app_name}/logs/") or n.startswith(f"{app_name}/data/")]
    if leftover:
        fail(f"压缩包里混进了运行残留（logs/data）：{leftover[:5]}，交付包必须为首次运行前状态")
    ok(f"压缩包结构校验通过：{len(names)} 个条目，含使用说明/交付目录说明，无 logs/data 残留")
    return zip_path


# ------------------------------------------------------------------ 步骤 4：安装包
def step_installer(defines: dict, iscc: str | None = None) -> Path:
    step(4, "编译安装包（Inno Setup → release/installer/）")
    app_name = defines["MyAppName"]
    version = defines["MyAppVersion"]
    iscc = iscc or find_iscc()
    info(f"ISCC：{iscc}")
    app_dir = GREEN / app_name
    assert_green_runtime_clean(app_dir)  # 双保险：安装包不能带上 logs/data
    guide = app_dir / GUIDE_NAME
    delivery_doc = app_dir / DELIVERY_DOC_NAME
    missing_docs = [p.name for p in (guide, delivery_doc) if not p.is_file()]
    if missing_docs:
        fail(
            f"绿色版根目录缺少交付必需文件：{'、'.join(missing_docs)}。\n"
            "  安装包会把整个绿色版目录装进 {app}，缺了用户就看不到使用说明/目录说明。\n"
            "  请完整构建（步骤③会复制进去），或先去掉 --skip-app 重跑。"
        )
    INSTALLER.mkdir(parents=True, exist_ok=True)

    expected = INSTALLER / f"{app_name}_Setup_{version}.exe"
    expected.unlink(missing_ok=True)  # 防止旧产物掩盖本次编译失败
    # Inno Setup 的相对路径（OutputDir / Source / SetupIconFile）以 .iss 所在目录为基准
    run([iscc, SETUP_ISS.name], cwd=DESKTOP, capture=True)

    if not expected.is_file():
        found = sorted(p.name for p in INSTALLER.glob("*.exe"))
        hint = "、".join(found) if found else "（目录为空）"
        fail(f"ISCC 已完成，但没找到 {expected.name}；目录里现有：{hint}")
    ok(f"安装包就绪：{expected}")
    ok(f"安装包大小：{fmt_size(expected.stat().st_size)}，{fmt_mtime(expected)}")
    return expected


# ------------------------------------------------------------------ 汇总
def summarize(items: list[tuple[str, Path | None, bool]]) -> None:
    """items: (说明, 路径, 是否为本次生成)。"""
    print(flush=True)
    print("=" * 72, flush=True)
    print("[汇总] 交付产物", flush=True)
    print("=" * 72, flush=True)
    for label, path, fresh in items:
        if path is None or not path.exists():
            print(f"  - {label}：缺失（本次未构建）", flush=True)
            continue
        if path.is_file():
            size = fmt_size(path.stat().st_size)
        else:
            size = fmt_size(sum(f.stat().st_size for f in path.rglob("*") if f.is_file()))
        flag = "" if fresh else "  （本次跳过，未重新生成）"
        print(f"  - {label}：{path}", flush=True)
        print(f"      大小 {size} | 修改时间 {fmt_mtime(path)}{flag}", flush=True)
    print(flush=True)
    print(f"[完成] 总耗时 {fmt_elapsed(time.time() - _STARTED)}", flush=True)
    print("  提示：运行 release\\green\\OV双层PDF转换器\\OV双层PDF转换器.exe --version 可查看版本，", flush=True)
    print("        --diagnose 可自检打包结果（报告在 logs\\diagnose.txt）。", flush=True)


# ------------------------------------------------------------------ 交付说明
def _artifact_stat(path: Path | None) -> tuple[str, str, int | None]:
    """返回 (大小文本, 修改时间文本, 文件数)；目录统计递归总大小，文件数仅对目录有意义。"""
    if path is None or not path.exists():
        return "（本次未构建）", "（本次未构建）", None
    if path.is_file():
        return fmt_size(path.stat().st_size), fmt_mtime(path), None
    files = [f for f in path.rglob("*") if f.is_file()]
    return fmt_size(sum(f.stat().st_size for f in files)), fmt_mtime(path), len(files)


def render_release_readme(defines: dict) -> Path | None:
    """把 desktop/README-release.md 里的占位符替换成本次构建的真实数据，写到 release/README.md。"""
    _section("生成交付说明（desktop/README-release.md → release/README.md）")
    if not README_TEMPLATE.is_file():
        warn(f"找不到交付说明模板：{README_TEMPLATE}，跳过生成")
        return None

    app_name = defines["MyAppName"]
    version = defines["MyAppVersion"]
    app_dir = GREEN / app_name
    green_size, green_date, green_files = _artifact_stat(app_dir)
    exe_size, exe_date, _ = _artifact_stat(app_dir / defines["MyAppExeName"])
    zip_name = f"{app_name}_{version}.zip"
    setup_name = f"{app_name}_Setup_{version}.exe"
    zip_size, zip_date, _ = _artifact_stat(GREEN / zip_name)
    setup_size, setup_date, _ = _artifact_stat(INSTALLER / setup_name)

    mapping = {
        "@@VERSION@@": version,
        "@@BUILD_TIME@@": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "@@GREEN_FILES@@": str(green_files if green_files is not None else "?"),
        "@@GREEN_SIZE@@": green_size,
        "@@GREEN_DATE@@": green_date,
        "@@EXE_SIZE@@": exe_size,
        "@@EXE_DATE@@": exe_date,
        "@@ZIP_NAME@@": zip_name,
        "@@ZIP_SIZE@@": zip_size,
        "@@ZIP_DATE@@": zip_date,
        "@@SETUP_NAME@@": setup_name,
        "@@SETUP_SIZE@@": setup_size,
        "@@SETUP_DATE@@": setup_date,
    }
    text = README_TEMPLATE.read_text(encoding="utf-8-sig")
    for key, value in mapping.items():
        text = text.replace(key, value)
    leftovers = sorted(set(re.findall(r"@@[A-Z_]+@@", text)))
    if leftovers:
        warn(f"交付说明模板里还有未替换的占位符：{', '.join(leftovers)}")
    try:
        RELEASE.mkdir(parents=True, exist_ok=True)
        RELEASE_README.write_text(text, encoding="utf-8")
    except OSError as exc:
        warn(f"交付说明写入失败：{exc}")
        return None
    ok(f"交付说明就绪：{RELEASE_README}（{fmt_size(RELEASE_README.stat().st_size)}）")
    return RELEASE_README


# ------------------------------------------------------------------ 主流程
def _abort(exc: BuildError) -> int:
    """统一的构建失败出口：中文原因 + 修复提示（不打印 Traceback 吓用户）。"""
    print(flush=True)
    print(f"[失败] {exc}", flush=True)
    print(f"  已耗时 {fmt_elapsed(time.time() - _STARTED)}；修复后可直接重跑（支持 --skip-* 分段构建）。", flush=True)
    return 1


def main(argv: list[str] | None = None) -> int:
    _utf8_stdout()
    parser = argparse.ArgumentParser(
        description="一键构建 OV 双层 PDF 转换器交付包（输出到 release/）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例：\n"
            "  python desktop/build_release.py                  # 完整构建（前端 → 应用 → zip → 安装包）\n"
            "  python desktop/build_release.py --skip-frontend  # 跳过前端（frontend/dist 已最新）\n"
            "  python desktop/build_release.py --skip-installer # 只出绿色版（没装 Inno Setup 时）\n"
        ),
    )
    parser.add_argument("--skip-frontend", action="store_true", help="跳过步骤①：前端 pnpm install / build")
    parser.add_argument("--skip-app", action="store_true", help="跳过步骤②：PyInstaller 应用包")
    parser.add_argument("--skip-installer", action="store_true", help="跳过步骤④：Inno Setup 安装包")
    args = parser.parse_args(argv)

    print("OV 双层 PDF 转换器 · 一键构建交付包", flush=True)
    print(f"仓库根：{ROOT}", flush=True)
    print(f"开始时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}", flush=True)

    defines: dict = {}
    try:
        defines = read_iss_defines()
        app_version, channel = check_version_consistency(defines)
    except BuildError as exc:
        return _abort(exc)
    info(
        f"版本：{defines['MyAppVersion']}（setup.iss 与 backend/app/version.py 一致，"
        f"发布通道 {channel or '未设置'}）"
    )
    info(f"应用名：{defines['MyAppName']} / 可执行文件：{defines['MyAppExeName']}")
    if os.name != "nt":
        warn("当前不是 Windows：PyInstaller 产物与 Inno Setup 安装包均面向 Windows，请在 Windows 上构建交付包。")

    app_dir = GREEN / defines["MyAppName"]
    built_app = built_zip = built_installer = False
    try:
        # 预检：中文相关源文件必须 UTF-8 with BOM（否则 Inno/记事本按 ANSI 解析会乱码）
        check_delivery_sources()
        # 预检：版本一致性已校验；首次使用说明模板内容也提前校验，避免构建完前端/应用包才发现缺失
        read_user_guide()
        # 预检：缺工具（ISCC）这类几秒钟就能发现的问题提前暴露，别等应用包构建完才失败
        iscc: str | None = None
        if not args.skip_installer:
            iscc = find_iscc()
            info(f"ISCC：{iscc}")

        if args.skip_frontend:
            if not (FRONTEND / "dist" / "index.html").is_file():
                fail("--skip-frontend 已指定，但 frontend/dist/index.html 不存在；请先完整构建一次")
            info("步骤① 前端：已跳过（使用现有 frontend/dist）")
        else:
            step_frontend()

        if args.skip_app:
            if not app_dir.is_dir():
                fail(f"--skip-app 已指定，但绿色版目录不存在：{app_dir}")
            info("步骤② 应用包：已跳过（复用现有 release/green/）")
        else:
            step_app(defines)
            built_app = True

        step_zip(defines)  # zip 只是把当前绿色版目录再打一次包，没有独立跳过开关
        built_zip = True

        if args.skip_installer:
            info("步骤④ 安装包：已跳过（--skip-installer）")
        else:
            step_installer(defines, iscc)
            built_installer = True

        # 收尾：交付目录必须是「首次运行前」状态（构建期间有人手滑跑过程序也要拦下来）
        clean_green_runtime(app_dir)
        assert_green_runtime_clean(app_dir)
        readme_path = render_release_readme(defines)
    except BuildError as exc:
        return _abort(exc)
    except KeyboardInterrupt:
        print("\n[中断] 用户取消构建。", flush=True)
        return 130

    installer_path = INSTALLER / f"{defines['MyAppName']}_Setup_{defines['MyAppVersion']}.exe"
    zip_path = GREEN / f"{defines['MyAppName']}_{defines['MyAppVersion']}.zip"
    summarize(
        [
            ("绿色版目录", app_dir, built_app),
            ("绿色版压缩包", zip_path, built_zip),
            ("安装包", installer_path, built_installer),
            ("交付说明", readme_path, readme_path is not None),
        ]
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
