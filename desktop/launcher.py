"""桌面启动器：起本地服务 + **原生窗口**（Edge WebView2）+ 托盘常驻。

分发形态：PyInstaller onedir 文件夹，双击 `OV双层PDF转换器.exe` 直接出窗口，不弹浏览器。

窗口优先级（逐级降级，任何一级失败都不影响下一级）：
1. `pywebview` + Edge WebView2 —— 真窗口：无地址栏、无标签页、有任务栏图标、可最小化；
2. `msedge --app=` / `chrome --app=` —— 用系统已装的 Chromium 开"应用窗口"（独立 user-data-dir，不污染用户浏览器）；
3. 默认浏览器 —— 最保守的兜底。

环境变量 `OV_WINDOW_MODE` 可强制：`auto`(默认) / `webview` / `app` / `browser`。
命令行 `--browser` 等价于 `OV_WINDOW_MODE=browser`。
命令行 `--version` 打印版本后直接退出；`--diagnose` 生成自检报告（`logs\\diagnose.txt`）。
命令行 `--server-only`（等价环境变量 `OV_WINDOW_MODE=none`）只启动本地服务、不开窗口、不启动托盘，
进程阻塞到被结束，供自动化验收/运维排障使用；不影响默认 auto 行为。
版本号唯一来源是 `backend/app/version.py` 的 `APP_VERSION`（构建时与 `desktop/setup.iss` 交叉校验）。

为什么不用 Electron / Tauri：
- Electron 自带一整套 Chromium（安装包 +180~250MB、内存翻倍），而本软件后端是 Python，
  再塞一个 Node 运行时属于两套运行时并存；
- Tauri 用系统 WebView2 体积最小，但需要 Rust 工具链编译，本机没有 Rust，且和现有
  PyInstaller + Inno Setup 流水线是两套构建体系。
- pywebview 同样用系统 WebView2（Win10/11 自带），纯 Python，直接进现有打包流水线，
  增量只有 ~2MB，窗口行为与 Electron 基本一致。
"""
from __future__ import annotations

import ctypes
import os
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

HOST = "127.0.0.1"
PORT = int(os.environ.get("OV_PORT", "8000"))
URL = f"http://{HOST}:{PORT}"
APP_TITLE = "OV 双层 PDF 转换器"


# ---------------------------------------------------------------- 版本
# 唯一来源：backend/app/version.py（随 PyInstaller 包一起分发，不在这里重复硬编码）
def app_version() -> str:
    """运行时版本号；读不到时返回「未知」而不是让程序启动失败。"""
    try:
        from app.version import APP_VERSION

        return APP_VERSION
    except Exception as e:  # noqa: BLE001 - 被拆包/极老产物也要能打开窗口
        log(f"读取版本号失败：{type(e).__name__}: {e}")
        return "未知"


def build_channel() -> str:
    try:
        from app.version import BUILD_CHANNEL

        return BUILD_CHANNEL
    except Exception:  # noqa: BLE001
        return "unknown"


# WebView2 Runtime 的注册表位置（Edge 与独立安装的 Runtime 都会登记在这里）
_WEBVIEW2_KEYS = (
    r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}",
    r"SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}",
)
_BROWSER_CANDIDATES = (
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
)


# ---------------------------------------------------------------- 环境
def base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def setup_env() -> None:
    """打包态：数据/配置放 exe 旁边，前端静态文件在 _internal/web。"""
    base = base_dir()
    if getattr(sys, "frozen", False):
        meipass = Path(getattr(sys, "_MEIPASS", base))
        os.environ.setdefault("OV_DATA_DIR", str(base / "data"))
        os.environ.setdefault("OV_FRONTEND_DIST", str(meipass / "web"))
        meipass_str = str(meipass)
        if meipass_str not in sys.path:
            sys.path.insert(0, meipass_str)
        # 无控制台模式下 stdout/stderr 为 None：重定向到日志文件，崩溃可查
        log_dir = base / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        fh = open(log_dir / "app.log", "a", buffering=1, encoding="utf-8")
        sys.stdout = fh
        sys.stderr = fh
        log(f"启动（打包版）：exe={sys.executable} _MEIPASS={meipass}")
    else:
        backend = Path(__file__).resolve().parent.parent / "backend"
        os.environ.setdefault("OV_FRONTEND_DIST", str(backend.parent / "frontend" / "dist"))
        if str(backend) not in sys.path:
            sys.path.insert(0, str(backend))


def log(msg: str) -> None:
    """带时间戳的阶段日志：窗口模式下这是唯一能看到启动过程的通道。"""
    try:
        import time as _t

        print(f"{_t.strftime('%Y-%m-%d %H:%M:%S')} [launcher] {msg}", flush=True)
    except Exception:
        pass


def _log_path(name: str = "app.log") -> Path:
    try:
        d = base_dir() / "logs"
        d.mkdir(parents=True, exist_ok=True)
        return d / name
    except Exception:
        return Path(os.environ.get("TEMP", ".")) / name


def fatal(title: str, detail: str) -> None:
    """启动失败：写 crash.log 并弹窗说明（窗口模式没有控制台，否则用户只会看到"打不开"）。"""
    import traceback

    stamp = __import__("time").strftime("%Y-%m-%d %H:%M:%S")
    body = f"{stamp} {title}\n{detail}\n"
    try:
        with open(_log_path("crash.log"), "a", encoding="utf-8") as fh:
            fh.write(body + "\n")
            traceback.print_exc(file=fh)
    except Exception:
        pass
    log(f"[FATAL] {title}: {detail.splitlines()[0] if detail else ''}")
    if os.environ.get("OV_NO_DIALOG") == "1":
        return
    try:
        import ctypes

        text = (
            f"{title}\n\n{detail[:1200]}\n\n"
            f"日志：{_log_path('crash.log')}\n"
            f"也可以运行「诊断.bat」把结果发给我们。"
        )
        ctypes.windll.user32.MessageBoxW(None, text, "OV 双层 PDF 转换器", 0x10)
    except Exception:
        pass


# ---------------------------------------------------------------- 端口 / 单实例
def port_open(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((host, port)) == 0


def wait_port(host: str, port: int, timeout: float = 120.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if port_open(host, port):
            return True
        time.sleep(0.3)
    return False


def acquire_single_instance() -> bool:
    """命名互斥体：已有实例返回 False（Windows）。非 Windows 一律当首个实例。"""
    if sys.platform != "win32":
        return True
    try:
        kernel32 = ctypes.windll.kernel32
        global _MUTEX_HANDLE
        _MUTEX_HANDLE = kernel32.CreateMutexW(None, False, f"Local\\ov-pdf-convert-{PORT}")
        return kernel32.GetLastError() != 183  # ERROR_ALREADY_EXISTS
    except Exception:
        return True


_MUTEX_HANDLE = None


# ---------------------------------------------------------------- 窗口后端
def has_webview2_runtime() -> bool:
    """检测 WebView2 Runtime 是否安装（Win10 常随 Edge 一起装，Win11 内置）。"""
    if sys.platform != "win32":
        return False
    try:
        import winreg

        for key in _WEBVIEW2_KEYS:
            for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                try:
                    with winreg.OpenKey(root, key) as k:
                        pv, _ = winreg.QueryValueEx(k, "pv")
                        if pv and pv != "0.0.0.0":
                            return True
                except OSError:
                    continue
    except Exception:
        return False
    return False


def find_browser() -> str | None:
    for p in _BROWSER_CANDIDATES:
        if Path(p).exists():
            return p
    return None


def _storage_path() -> Path:
    d = base_dir() / "data" / "webview"
    d.mkdir(parents=True, exist_ok=True)
    return d


class Bridge:
    """暴露给前端的桌面能力：``window.pywebview.api.*``。

    参考软件是选本机文件夹路径工作的，浏览器拿不到路径；这里把原生对话框开给前端，
    界面就能做成"原图像存储文件夹 → 合并后存储文件夹 → 开始"这种操作顺序。
    """

    def pick_folder(self, initial: str = "") -> str:
        """弹系统文件夹选择框，返回绝对路径；取消返回空串。"""
        try:
            import webview

            win = webview.active_window()
            if win is None:
                return ""
            dialog = getattr(webview, "FileDialog", None)
            kind = dialog.FOLDER if dialog is not None else webview.FOLDER_DIALOG
            res = win.create_file_dialog(kind, directory=str(initial or ""))
            if not res:
                return ""
            return str(res[0])
        except Exception as e:
            log(f"pick_folder 失败：{type(e).__name__}: {e}")
            return ""

    def pick_file(self, initial: str = "") -> str:
        """弹文件选择框（默认 xlsx / 图片），返回绝对路径；取消返回空串。"""
        try:
            import webview

            win = webview.active_window()
            if win is None:
                return ""
            dialog = getattr(webview, "FileDialog", None)
            kind = dialog.OPEN if dialog is not None else webview.OPEN_DIALOG
            types = ("Excel 分件表 (*.xlsx)", "所有文件 (*.*)")
            res = win.create_file_dialog(kind, directory=str(initial or ""), file_types=types)
            if not res:
                return ""
            return str(res[0])
        except Exception as e:
            log(f"pick_file 失败：{type(e).__name__}: {e}")
            return ""

    def open_path(self, path: str) -> bool:
        """在资源管理器中打开路径（目录或文件所在目录）。"""
        try:
            p = Path(str(path))
            if p.is_file():
                p = p.parent
            if not p.exists():
                return False
            os.startfile(str(p))  # noqa: S606
            return True
        except Exception as e:
            log(f"open_path 失败：{type(e).__name__}: {e}")
            return False

    def app_info(self) -> dict:
        return {
            "mode": "webview2",
            "title": APP_TITLE,
            "version": app_version(),
            "build_channel": build_channel(),
            "frozen": bool(getattr(sys, "frozen", False)),
        }


def screen_size() -> tuple[int, int]:
    """主显示器逻辑分辨率（多屏时别把窗口丢到别的屏上）。"""
    try:
        import ctypes

        u = ctypes.windll.user32
        w, h = int(u.GetSystemMetrics(0)), int(u.GetSystemMetrics(1))
        return (w, h) if w > 0 and h > 0 else (1920, 1080)
    except Exception:
        return (1920, 1080)


def run_webview_window(url: str) -> bool:
    """pywebview + WebView2 原生窗口。阻塞到窗口关闭，返回是否成功用上。"""
    if not has_webview2_runtime():
        log("未检测到 WebView2 Runtime，跳过原生窗口")
        return False
    try:
        import webview
    except Exception as e:  # 依赖缺失
        log(f"pywebview 不可用：{e}")
        return False

    try:
        icon = Path(__file__).resolve().parent / "icon.ico"
        kwargs = {}
        if icon.exists():
            kwargs["icon"] = str(icon)
        # 导出清单 / 打包下载都要走浏览器下载通道：pywebview 默认是关掉的，
        # 关掉时 DownloadStarting 会被 Cancel —— 用户点「导出清单」会毫无反应。
        # 打开后弹系统"另存为"对话框，默认落在「下载」目录。
        try:
            webview.settings["ALLOW_DOWNLOADS"] = True
            webview.settings["OPEN_DEVTOOLS_IN_DEBUG"] = False
            log(f"下载通道已开：ALLOW_DOWNLOADS={webview.settings.get('ALLOW_DOWNLOADS')}")
        except Exception:
            pass
        # 窗口居中到**主显示器**：多屏时窗口可能被放到另一块屏（甚至关掉的屏）上，
        # 用户体感就是"双击了没反应"。
        sw, sh = screen_size()
        wx = max(0, (sw - 1440) // 2)
        wy = max(0, (sh - 900) // 2 - 40)
        log(f"主屏 {sw}×{sh} → 窗口位置 ({wx},{wy})")
        webview.create_window(
            APP_TITLE,
            url,
            width=1440,
            height=900,
            x=wx,
            y=wy,
            min_size=(1100, 700),
            text_select=True,
            confirm_close=False,
            background_color="#F2F4F7",
            js_api=Bridge(),
        )
        # private_mode=False + storage_path：保住 localStorage（默认 DPI / 命名模板等界面设置）
        webview.start(
            debug=False,
            private_mode=False,
            storage_path=str(_storage_path()),
            **kwargs,
        )
        return True
    except Exception as e:
        log(f"原生窗口启动失败：{type(e).__name__}: {e}")
        return False


def run_app_mode_window(url: str) -> bool:
    """用系统 Chromium 的 --app 开应用窗口；独立 user-data-dir，避免干扰用户浏览器。"""
    exe = find_browser()
    if not exe:
        log("未找到 Edge/Chrome，无法用应用窗口模式")
        return False
    profile = base_dir() / "data" / "browser-profile"
    profile.mkdir(parents=True, exist_ok=True)
    args = [
        exe,
        f"--app={url}",
        f"--user-data-dir={profile}",
        "--window-size=1440,900",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-features=Translate",
    ]
    try:
        proc = subprocess.Popen(args)
    except Exception as e:
        log(f"应用窗口启动失败：{e}")
        return False
    proc.wait()  # 独立 profile ⇒ 窗口关闭即进程退出
    return True


def start_url() -> str:
    """把命令行参数变成深链：

    - 第一个存在的目录 → ``?folder=<绝对路径>``（拖文件夹到 exe 上即可直接扫该目录）
    - ``--nav=convert`` / ``--nav settings`` → ``?nav=<页>``（排障、直达某页）
    """
    from urllib.parse import quote

    folder = ""
    nav = ""
    for arg in sys.argv[1:]:
        if not arg or not arg.startswith("-"):
            continue
        if arg.startswith("--nav"):
            nav = arg.split("=", 1)[1].strip() if "=" in arg else ""
            continue
    for arg in sys.argv[1:]:
        if not arg or arg.startswith("-"):
            continue
        try:
            p = Path(arg).expanduser()
            if p.is_dir():
                folder = str(p)
                break
        except Exception:
            continue

    qs = []
    if nav:
        qs.append(f"nav={quote(nav)}")
    if folder:
        qs.append(f"folder={quote(folder)}")
    return f"{URL}/?{'&'.join(qs)}" if qs else URL


def open_window(url: str) -> str:
    """按优先级打开窗口，返回实际模式（``failed`` = 三种方式都失败）。"""
    mode = (os.environ.get("OV_WINDOW_MODE") or "auto").strip().lower()
    try:
        if mode in ("webview", "auto") and run_webview_window(url):
            return "webview2"
        if mode in ("app", "auto") and run_app_mode_window(url):
            return "edge-app"
        log("降级到默认浏览器")
        return "browser" if webbrowser.open(url) else "failed"
    except Exception as e:  # noqa: BLE001
        log(f"打开窗口异常：{type(e).__name__}: {e}")
        return "failed"
    return "browser"


# ---------------------------------------------------------------- 托盘
def make_icon():
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (256, 256), (16, 185, 129, 255))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([16, 16, 240, 240], radius=40, fill=(16, 185, 129, 255))
    d.text((128, 118), "OV", fill="white", anchor="mm")
    try:
        from PIL import ImageFont

        f = ImageFont.truetype(r"C:\Windows\Fonts\msyhbd.ttc", 96)
        d.rounded_rectangle([16, 16, 240, 240], radius=40, fill=(16, 185, 129, 255))
        d.text((128, 120), "OV", fill="white", font=f, anchor="mm")
    except Exception:
        pass
    return img


def start_tray(server=None, on_quit=None):
    """托盘常驻（非阻塞）。菜单：打开界面 / 退出。失败不影响主流程。"""
    try:
        import pystray
    except Exception as e:
        log(f"托盘不可用：{e}")
        return None

    def do_quit(icon=None, item=None):
        try:
            if server is not None:
                server.should_exit = True
        except Exception:
            pass
        try:
            if on_quit:
                on_quit()
        except Exception:
            pass
        try:
            icon.stop()
        except Exception:
            pass
        os._exit(0)

    def do_open(icon=None, item=None):
        try:
            import webview

            win = webview.active_window()
            if win is not None:
                win.restore()
                win.show()
                return
        except Exception:
            pass
        webbrowser.open(URL)

    menu = pystray.Menu(
        pystray.MenuItem("打开界面", do_open, default=True),
        pystray.MenuItem("退出", do_quit),
    )
    try:
        icon = pystray.Icon("ov-pdf-convert", make_icon(), APP_TITLE, menu)
        icon.run_detached()
        return icon
    except Exception as e:
        log(f"托盘启动失败：{e}")
        return None


# ---------------------------------------------------------------- 版本命令
def show_version() -> int:
    """``--version``：打印版本后直接退出，不起服务、不开窗口。

    打包版是窗口程序（没有控制台），``setup_env`` 已把 stdout/stderr 重定向到
    ``logs\\app.log``，所以版本行一定能落进日志；从命令行/脚本启动时也能直接看到输出。
    """
    text = f"OV双层PDF转换器 {app_version()}"
    print(text, flush=True)
    log(f"--version：{text}")
    return 0


# ---------------------------------------------------------------- 诊断
def diagnose() -> int:
    """``--diagnose``：把启动环境、端口、WebView2、依赖导入情况写进 logs/diagnose.txt 并弹窗。"""
    setup_env()
    lines: list[str] = []

    def add(k: str, v: object) -> None:
        lines.append(f"{k}: {v}")

    add("时间", __import__("time").strftime("%Y-%m-%d %H:%M:%S"))
    add("版本", app_version())
    add("发布通道", build_channel())
    add("打包态", bool(getattr(sys, "frozen", False)))
    add("exe", sys.executable)
    add("base_dir", base_dir())
    add("Python", sys.version.replace("\n", " "))
    add("工作目录", os.getcwd())
    add("OV_DATA_DIR", os.environ.get("OV_DATA_DIR", ""))
    add("OV_FRONTEND_DIST", os.environ.get("OV_FRONTEND_DIST", ""))
    add("前端 dist 存在", Path(os.environ.get("OV_FRONTEND_DIST", "")).exists())
    add("index.html 存在", (Path(os.environ.get("OV_FRONTEND_DIST", "")) / "index.html").exists())
    add("数据目录可写", os.access(str(base_dir() / "data"), os.W_OK) if (base_dir() / "data").exists() else "目录不存在（首次启动会自动建）")
    add("端口", f"{HOST}:{PORT}")
    add("端口已被占用", port_open(HOST, PORT))
    add("窗口模式(env)", os.environ.get("OV_WINDOW_MODE", "auto"))
    try:
        add("WebView2 Runtime", has_webview2_runtime())
    except Exception as e:  # noqa: BLE001
        add("WebView2 Runtime", f"检测失败: {e}")
    try:
        import webview  # noqa: F401

        add("pywebview 导入", "OK")
    except Exception as e:  # noqa: BLE001
        add("pywebview 导入", f"失败: {e}")
    try:
        import uvicorn  # noqa: F401

        add("uvicorn 导入", "OK")
    except Exception as e:  # noqa: BLE001
        add("uvicorn 导入", f"失败: {e}")
    try:
        from app.main import app as _app  # noqa: F401

        add("app.main 导入", "OK")
    except Exception as e:  # noqa: BLE001
        import traceback

        add("app.main 导入", f"失败: {e}")
        lines.append(traceback.format_exc())
    try:
        from app.core.ocr.factory import create_engine  # noqa: F401

        add("OCR 引擎模块", "OK")
    except Exception as e:  # noqa: BLE001
        add("OCR 引擎模块", f"失败: {e}")
    try:
        import onnxruntime as ort

        add("onnxruntime providers", ort.get_available_providers())
    except Exception as e:  # noqa: BLE001
        add("onnxruntime", f"失败: {e}")

    text = "\n".join(lines)
    path = _log_path("diagnose.txt")
    try:
        path.write_text(text, encoding="utf-8")
    except Exception:
        pass
    log("诊断完成：\n" + text)
    if os.environ.get("OV_NO_DIALOG") != "1":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(
                None,
                (text[:1500] + f"\n\n已保存：{path}") if len(text) > 1500 else text + f"\n\n已保存：{path}",
                "OV 双层 PDF 转换器 · 诊断",
                0x40,
            )
        except Exception:
            pass
    return 0


# ---------------------------------------------------------------- 主流程
def preflight() -> str:
    """启动前的硬检查：返回空串表示通过，否则返回给用户看的原因。

    最常见的一种"打不开"就是把 exe 单独拷到桌面双击 —— onedir 包必须和
    ``_internal`` 一起走，否则会缺 DLL / 缺模块，窗口模式下看起来就是毫无反应。
    """
    if not getattr(sys, "frozen", False):
        return ""
    base = base_dir()
    internal = base / "_internal"
    if not internal.is_dir():
        return (
            "缺少 _internal 目录：exe 必须和整个文件夹一起复制/移动。\n"
            f"当前 exe 位置：{sys.executable}\n"
            f"期望旁边有：{internal}\n"
            "请把安装目录整体拷过去，或重新运行安装包。"
        )
    web = internal / "web" / "index.html"
    if not web.is_file():
        return (
            "前端资源缺失：_internal\\web\\index.html 不存在。\n"
            "安装包可能没解压完整，请重新安装。"
        )
    return ""


def main() -> int:
    problem = preflight()
    if problem:
        fatal("无法启动", problem)
        return 2
    setup_env()
    if "--version" in sys.argv:
        return show_version()
    if "--diagnose" in sys.argv:
        return diagnose()
    if "--browser" in sys.argv:
        os.environ["OV_WINDOW_MODE"] = "browser"
    if "--server-only" in sys.argv:
        os.environ["OV_WINDOW_MODE"] = "none"
    server_only = (os.environ.get("OV_WINDOW_MODE") or "").strip().lower() == "none"
    if server_only:
        log("server-only 模式：只启动本地服务，不打开窗口、不启动托盘（结束进程即退出）")

    log("阶段 1/4：环境就绪")
    first = acquire_single_instance()
    url = start_url()
    log(f"阶段 2/4：单实例={first} 端口 {HOST}:{PORT} 已占用={port_open(HOST, PORT)} url={url}")

    # 已有实例在跑：普通模式只开窗口连过去；server-only 模式保持阻塞（不重复起服务）
    if port_open(HOST, PORT):
        if server_only:
            log("server-only：端口已有服务，不重复启动；保持阻塞直到进程被结束")
            try:
                while True:
                    time.sleep(0.5)
            except KeyboardInterrupt:
                log("server-only：收到中断，退出")
            return 0
        log("检测到已在运行的服务，直接开窗口")
        mode = open_window(url)
        log(f"窗口模式：{mode}")
        return 0

    import uvicorn

    from app.main import app  # noqa: E402  需在 setup_env 之后导入

    server = uvicorn.Server(uvicorn.Config(app, host=HOST, port=PORT, log_level="warning"))
    threading.Thread(target=server.run, daemon=True, name="uvicorn").start()

    # 首次启动可能被杀毒软件实时扫描拖慢，等待放宽到 120s
    if not wait_port(HOST, PORT, timeout=120):
        log("服务启动失败")
        fatal(
            "本地服务没能启动",
            f"等待 {HOST}:{PORT} 超时 120 秒。\n"
            f"可能原因：端口被占用、安全软件拦截、或安装目录只读。\n"
            f"请先运行「诊断.bat」并把 logs\\diagnose.txt 发回。",
        )
        return 1

    owns_server = first
    log(f"阶段 3/4：服务就绪（服务归本进程：{owns_server}）")

    if server_only:
        log(
            "阶段 4/4：server-only 模式（--server-only / OV_WINDOW_MODE=none）："
            f"服务地址 {URL}，不打开窗口、不启动托盘；结束本进程即退出"
        )
        try:
            while True:
                time.sleep(0.5)
        except KeyboardInterrupt:
            log("server-only：收到中断，准备退出")
        if owns_server:
            try:
                server.should_exit = True
            except Exception:
                pass
        return 0

    tray = start_tray(server=server, on_quit=None) if owns_server else None

    mode = open_window(url)
    log(f"阶段 4/4：窗口模式 {mode}（服务归本进程：{owns_server}）")
    if mode == "failed":
        fatal(
            "窗口没能打开",
            "WebView2 原生窗口、Edge 应用窗口、默认浏览器三种方式都失败了。\n"
            "请运行「诊断.bat」检查 WebView2 Runtime 与浏览器是否可用。",
        )

    # 窗口关闭 → 停服务
    if owns_server:
        try:
            server.should_exit = True
        except Exception:
            pass
    if tray is not None:
        try:
            tray.stop()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    import multiprocessing

    multiprocessing.freeze_support()  # 冻结环境多进程子进程保护
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except BaseException as exc:  # noqa: BLE001 - 窗口模式下没有控制台，必须留痕+弹窗
        import traceback

        tb = traceback.format_exc()
        try:
            sys.stderr.write(tb)
        except Exception:
            pass
        fatal("程序启动失败（未捕获异常）", f"{type(exc).__name__}: {exc}\n\n{tb[-1500:]}")
        sys.exit(3)
