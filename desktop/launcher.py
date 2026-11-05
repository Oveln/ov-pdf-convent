"""桌面启动器：起本地服务 + **原生窗口**（Edge WebView2）+ 托盘常驻。

分发形态：PyInstaller onedir 文件夹，双击 `OV双层PDF转换器.exe` 直接出窗口，不弹浏览器。

窗口优先级（逐级降级，任何一级失败都不影响下一级）：
1. `pywebview` + Edge WebView2 —— 真窗口：无地址栏、无标签页、有任务栏图标、可最小化；
2. `msedge --app=` / `chrome --app=` —— 用系统已装的 Chromium 开"应用窗口"（独立 user-data-dir，不污染用户浏览器）；
3. 默认浏览器 —— 最保守的兜底。

环境变量 `OV_WINDOW_MODE` 可强制：`auto`(默认) / `webview` / `app` / `browser`。
命令行 `--browser` 等价于 `OV_WINDOW_MODE=browser`。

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
    else:
        backend = Path(__file__).resolve().parent.parent / "backend"
        os.environ.setdefault("OV_FRONTEND_DIST", str(backend.parent / "frontend" / "dist"))
        if str(backend) not in sys.path:
            sys.path.insert(0, str(backend))


def log(msg: str) -> None:
    try:
        print(f"[launcher] {msg}", flush=True)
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
        return {"mode": "webview2", "title": APP_TITLE, "frozen": bool(getattr(sys, "frozen", False))}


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
        webview.create_window(
            APP_TITLE,
            url,
            width=1440,
            height=900,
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
    """按优先级打开窗口，返回实际模式。"""
    mode = (os.environ.get("OV_WINDOW_MODE") or "auto").strip().lower()
    if mode in ("webview", "auto") and run_webview_window(url):
        return "webview2"
    if mode in ("app", "auto") and run_app_mode_window(url):
        return "edge-app"
    log("降级到默认浏览器")
    webbrowser.open(url)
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


# ---------------------------------------------------------------- 主流程
def main() -> int:
    setup_env()
    if "--browser" in sys.argv:
        os.environ["OV_WINDOW_MODE"] = "browser"

    first = acquire_single_instance()
    url = start_url()

    # 已有实例在跑：只开窗口连过去，不重复起服务
    if port_open(HOST, PORT):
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
        return 1

    owns_server = first
    tray = start_tray(server=server, on_quit=None) if owns_server else None

    mode = open_window(url)
    log(f"窗口模式：{mode}（服务归本进程：{owns_server}）")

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
    sys.exit(main())
