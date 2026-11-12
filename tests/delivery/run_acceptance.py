#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""OV 双层 PDF 转换器 · 交付包独立验收工具（QA）

一条命令跑完对 release/ 交付产物（安装包 / 绿色版 zip / 绿色版目录）的独立验收：

    backend\\.venv\\Scripts\\python.exe tests\\delivery\\run_acceptance.py

设计原则
--------
* **独立**：只读交付产物 + 调公开 HTTP API，不 import 产品代码、不改产品文件。
* **可重复**：所有临时安装/解压/输出都落在 ``.tmp\\delivery\\<run>``，结束清理；
  真实 ``%LOCALAPPDATA%\\Programs\\OV双层PDF转换器`` 安装目录绝不写入。
* **证据化**：每条用例都给 PASS/FAIL/PENDING/BLOCKED + 证据路径，结果写
  ``results.json`` / ``summary.md`` / ``console.log``。
* **无窗口起服务**：
  - 1.1.0+ 使用产品自带的 ``--server-only``（阻塞、无窗口、无托盘）；
  - 1.0.0 没有该参数，退化为 QA 技巧：exe 启动、服务就绪后按“线程创建时间”
    挂起 launcher 主线程，使窗口/退出逻辑停住、服务线程继续工作（不改产品）。
  两种方式都会在结束时终止进程树并确认端口关闭。

安装器用例（安装/升级/卸载/快捷方式/注册项）需要写 HKCU 与开始菜单：
  * 默认（普通沙箱/低完整性会话）→ BLOCKED（附实测拒绝证据），不做任何注册表写入；
  * 指定 ``--allow-system-install`` 且在正常/提权会话运行时 → 全流程执行，并在
    开始前备份、结束后还原真实安装的卸载注册项与快捷方式，逐项校验“真实安装未被污染”。

退出码：0 = 无 FAIL（PENDING/BLOCKED 不算失败）；1 = 有 FAIL；2 = 运行环境不满足。
"""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.request
import zipfile
from ctypes import wintypes
from datetime import datetime
from pathlib import Path

try:
    import requests
except Exception:  # pragma: no cover
    print("缺少 requests：请用 backend\\.venv\\Scripts\\python.exe 运行本脚本")
    raise

try:
    import pymupdf
except Exception:  # pragma: no cover
    pymupdf = None

try:
    import winreg
except Exception:  # pragma: no cover
    winreg = None

APP_NAME = "OV双层PDF转换器"
EXE_NAME = f"{APP_NAME}.exe"
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\{8A1C3B2D-4E5F-46A0-9B8C-7D6E5F4A3B2C}_is1"
APP_ID = "{8A1C3B2D-4E5F-46A0-9B8C-7D6E5F4A3B2C}"
DEFAULT_PORT = 8123

STATUS_ORDER = {"FAIL": 0, "BLOCKED": 1, "PENDING": 2, "PASS": 3, "SKIP": 4}

# --------------------------------------------------------------------------- 输出


class Tee:
    """同时写控制台与 console.log。"""

    def __init__(self, path: Path):
        self.path = path
        self.fh = open(path, "w", encoding="utf-8")

    def write(self, msg: str = "") -> None:
        print(msg)
        self.fh.write(msg + "\n")
        self.fh.flush()

    def close(self) -> None:
        try:
            self.fh.close()
        except Exception:
            pass


class Recorder:
    def __init__(self, tee: Tee):
        self.tee = tee
        self.cases: list[dict] = []
        self.t0 = time.time()

    def add(self, cid: str, name: str, status: str, detail: str = "",
            evidence: str = "") -> dict:
        assert status in STATUS_ORDER, status
        case = {
            "id": cid, "name": name, "status": status,
            "detail": str(detail), "evidence": str(evidence),
            "seconds": round(time.time() - self.t0, 1),
        }
        self.cases.append(case)
        line = f"[{status:<7}] {cid:<6} {name}"
        if detail:
            line += f"  :: {detail}"
        self.tee.write(line)
        return case

    def statuses(self) -> dict:
        out = {k: 0 for k in STATUS_ORDER}
        for c in self.cases:
            out[c["status"]] += 1
        return out

    def exit_code(self) -> int:
        return 1 if any(c["status"] == "FAIL" for c in self.cases) else 0


# --------------------------------------------------------------------------- 基础工具


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def run_cmd(cmd: list[str], *, timeout: float = 600, cwd: Path | None = None,
            env: dict | None = None) -> dict:
    t0 = time.time()
    try:
        p = subprocess.run([str(c) for c in cmd], capture_output=True,
                           timeout=timeout, cwd=str(cwd) if cwd else None,
                           env=env)
        return {
            "rc": p.returncode,
            "out": p.stdout.decode("utf-8", "replace"),
            "err": p.stderr.decode("utf-8", "replace"),
            "secs": round(time.time() - t0, 2),
            "cmd": " ".join(str(c) for c in cmd),
        }
    except subprocess.TimeoutExpired as e:
        out = (e.stdout or b"").decode("utf-8", "replace") if isinstance(e.stdout, bytes) else str(e.stdout or "")
        err = (e.stderr or b"").decode("utf-8", "replace") if isinstance(e.stderr, bytes) else str(e.stderr or "")
        return {"rc": -9, "out": out, "err": err, "secs": round(time.time() - t0, 2),
                "cmd": " ".join(str(c) for c in cmd), "timeout": True}
    except FileNotFoundError as e:
        return {"rc": -2, "out": "", "err": f"找不到可执行文件: {e}",
                "secs": round(time.time() - t0, 2),
                "cmd": " ".join(str(c) for c in cmd)}


def ver_tuple(text: str) -> tuple:
    nums = re.findall(r"\d+", text or "")
    return tuple(int(x) for x in nums[:3]) + (0,) * (3 - len(nums[:3]))


def at_least(version: str, minimum: str) -> bool:
    return ver_tuple(version) >= ver_tuple(minimum)


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        try:
            return path.read_text(encoding="gbk", errors="replace")
        except Exception:
            return ""


# --------------------------------------------------------------------------- Windows API


kernel32 = ctypes.WinDLL("kernel32", use_last_error=True) if os.name == "nt" else None
ntdll = ctypes.WinDLL("ntdll") if os.name == "nt" else None

TH32CS_SNAPTHREAD = 0x00000004
TH32CS_SNAPPROCESS = 0x00000002
THREAD_QUERY_INFORMATION = 0x0040
THREAD_SUSPEND_RESUME = 0x0002
PROCESS_TERMINATE = 0x0001


class THREADENTRY32(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
        ("th32ThreadID", wintypes.DWORD), ("th32OwnerProcessID", wintypes.DWORD),
        ("tpBasePri", ctypes.c_long), ("tpDeltaPri", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
    ]


class PROCESSENTRY32(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_void_p),
        ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_char * 260),
    ]


class FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]


def _threads_by_creation(pid: int) -> list[tuple[int, int]]:
    """[(creation_100ns, tid)]，按创建时间升序；第一个即主线程。"""
    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPTHREAD, 0)
    if snap == -1:
        return []
    entry = THREADENTRY32()
    entry.dwSize = ctypes.sizeof(THREADENTRY32)
    out: list[tuple[int, int]] = []
    ok = kernel32.Thread32First(snap, ctypes.byref(entry))
    while ok:
        if entry.th32OwnerProcessID == pid:
            h = kernel32.OpenThread(THREAD_QUERY_INFORMATION, False, entry.th32ThreadID)
            if h:
                c, e, k, u = FILETIME(), FILETIME(), FILETIME(), FILETIME()
                if kernel32.GetThreadTimes(h, ctypes.byref(c), ctypes.byref(e),
                                           ctypes.byref(k), ctypes.byref(u)):
                    out.append(((c.dwHighDateTime << 32) | c.dwLowDateTime,
                                entry.th32ThreadID))
                kernel32.CloseHandle(h)
        ok = kernel32.Thread32Next(snap, ctypes.byref(entry))
    kernel32.CloseHandle(snap)
    out.sort()
    return out


def _suspend_thread(tid: int) -> bool:
    h = kernel32.OpenThread(THREAD_SUSPEND_RESUME, False, tid)
    if not h:
        return False
    rc = ntdll.NtSuspendThread(h, None)
    kernel32.CloseHandle(h)
    return rc == 0


def _resume_thread(tid: int) -> bool:
    h = kernel32.OpenThread(THREAD_SUSPEND_RESUME, False, tid)
    if not h:
        return False
    rc = ntdll.NtResumeThread(h, None)
    kernel32.CloseHandle(h)
    return rc == 0


def _process_children_map() -> dict[int, list[int]]:
    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == -1:
        return {}
    entry = PROCESSENTRY32()
    entry.dwSize = ctypes.sizeof(PROCESSENTRY32)
    out: dict[int, list[int]] = {}
    ok = kernel32.Process32First(snap, ctypes.byref(entry))
    while ok:
        out.setdefault(int(entry.th32ParentProcessID), []).append(int(entry.th32ProcessID))
        ok = kernel32.Process32Next(snap, ctypes.byref(entry))
    kernel32.CloseHandle(snap)
    return out


def kill_pid_tree(pid: int) -> list[int]:
    """尽力终止 pid 及其后代（同用户子进程）；返回仍存活的 pid 列表。"""
    try:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                       capture_output=True, timeout=30)
    except Exception:
        pass
    time.sleep(0.3)
    children = _process_children_map()

    def descendants(root: int) -> list[int]:
        out, stack = [], [root]
        while stack:
            cur = stack.pop()
            for c in children.get(cur, []):
                out.append(c)
                stack.append(c)
        return out

    pids = descendants(pid) + [pid]
    for p in reversed(pids):
        h = kernel32.OpenProcess(PROCESS_TERMINATE, False, p)
        if h:
            kernel32.TerminateProcess(h, 1)
            kernel32.CloseHandle(h)
    time.sleep(0.5)
    return [p for p in pids if _pid_alive(p)]


def _pid_alive(pid: int) -> bool:
    """进程是否仍存活（用退出码而不是句柄可打开，避免僵尸进程误判）。"""
    h = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    code = wintypes.DWORD()
    ok = kernel32.GetExitCodeProcess(h, ctypes.byref(code))
    kernel32.CloseHandle(h)
    return bool(ok) and code.value == 259  # STILL_ACTIVE


def window_titles(pid: int) -> list[str]:
    """枚举进程的顶层窗口标题（用于记录“弹窗阻塞”证据）。"""
    titles: list[str] = []
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        cb = WNDENUMPROC(lambda hwnd, _l: _window_title_cb(user32, hwnd, pid, titles))
        user32.EnumWindows(cb, 0)
    except Exception:
        pass
    return titles


def _window_title_cb(user32, hwnd, pid: int, titles: list[str]) -> bool:
    try:
        wnd_pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(wnd_pid))
        if wnd_pid.value != pid:
            return True
        buf = ctypes.create_unicode_buffer(512)
        user32.GetWindowTextW(hwnd, buf, 512)
        if buf.value:
            titles.append(buf.value)
    except Exception:
        pass
    return True


def window_texts(pid: int) -> list[str]:
    """读取进程顶层窗口内所有子控件文本（弹窗正文，证据用）。"""
    texts: list[str] = []
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        top: list[int] = []

        def _collect_top(hwnd, _l):
            wnd_pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(wnd_pid))
            if wnd_pid.value == pid:
                top.append(hwnd)
            return True

        user32.EnumWindows(WNDENUMPROC(_collect_top), 0)
        for hwnd in top:
            def _collect_child(child, _l, _root=hwnd):
                buf = ctypes.create_unicode_buffer(1024)
                user32.GetWindowTextW(child, buf, 1024)
                if buf.value.strip():
                    texts.append(buf.value.strip())
                return True

            user32.EnumChildWindows(hwnd, WNDENUMPROC(_collect_child), 0)
    except Exception:
        pass
    return texts


def port_open(port: int, host: str = "127.0.0.1", timeout: float = 0.4) -> bool:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        return s.connect_ex((host, port)) == 0


# --------------------------------------------------------------------------- 应用持有器


class AppHolder:
    """让打包版 exe 在无窗口环境下常驻，供 HTTP 验收。

    * 1.1.0+：``exe --server-only``（产品能力）；
    * 1.0.0：服务就绪后挂起主线程（QA 兼容技巧）。
    """

    def __init__(self, exe: Path, port: int, workdir: Path, log: Tee,
                 use_server_only: bool):
        self.exe = exe
        self.port = port
        self.base = f"http://127.0.0.1:{port}"
        self.workdir = workdir
        self.log = log
        self.proc: subprocess.Popen | None = None
        self.mode = ""
        self.suspended_tid: int | None = None
        self.use_server_only = use_server_only
        self.session = requests.Session()

    # -- 就绪探测
    def _api_ok(self, timeout: float = 0.3) -> bool:
        try:
            with urllib.request.urlopen(self.base + "/api/system", timeout=timeout) as r:
                return r.status == 200
        except Exception:
            return False

    def _wait_ready(self, proc: subprocess.Popen, timeout: float = 150) -> bool:
        end = time.time() + timeout
        while time.time() < end:
            if proc.poll() is not None:
                return False
            if self._api_ok(0.15):
                return True
            time.sleep(0.01)
        return False

    def _env(self) -> dict:
        env = dict(os.environ)
        env.update({
            "OV_NO_DIALOG": "1",
            "OV_PORT": str(self.port),
            "OV_WINDOW_MODE": "webview",
        })
        return env

    def start(self, attempts: int = 3) -> bool:
        for i in range(1, attempts + 1):
            if self.use_server_only and self._start_server_only():
                self.log.write(f"  [holder] --server-only 就绪 pid={self.proc.pid}")
                return True
            if self._start_suspend():
                self.log.write(f"  [holder] 主线程挂起模式就绪 pid={self.proc.pid} "
                               f"tid={self.suspended_tid}")
                return True
            self.log.write(f"  [holder] 第 {i}/{attempts} 次启动未成功，重试")
            self.stop(quiet=True)
            time.sleep(0.5)
        return False

    # -- 方式 1：产品 --server-only
    def _start_server_only(self) -> bool:
        try:
            proc = subprocess.Popen([str(self.exe), "--server-only"], env=self._env(),
                                    cwd=str(self.workdir))
        except Exception:
            return False
        if not self._wait_ready(proc, 150):
            try:
                proc.kill()
            except Exception:
                pass
            return False
        # 阻塞模式校验：等 2.5s 仍存活且 API 正常
        for _ in range(5):
            time.sleep(0.5)
            if proc.poll() is not None or not self._api_ok(0.4):
                try:
                    proc.kill()
                except Exception:
                    pass
                return False
        self.proc = proc
        self.mode = "server-only"
        self.use_server_only = True
        return True

    # -- 方式 2：挂起主线程（1.0.0 兼容）
    def _start_suspend(self) -> bool:
        try:
            proc = subprocess.Popen([str(self.exe)], env=self._env(), cwd=str(self.workdir))
        except Exception:
            return False
        if not self._wait_ready(proc, 150):
            try:
                proc.kill()
            except Exception:
                pass
            return False
        threads = _threads_by_creation(proc.pid)
        if not threads:
            try:
                proc.kill()
            except Exception:
                pass
            return False
        main_tid = threads[0][1]
        if not _suspend_thread(main_tid):
            try:
                proc.kill()
            except Exception:
                pass
            return False
        held = True
        for _ in range(15):
            time.sleep(0.1)
            if not self._api_ok(0.25):
                held = False
                break
        if not held:
            _resume_thread(main_tid)
            try:
                proc.kill()
            except Exception:
                pass
            return False
        self.proc = proc
        self.mode = "suspend-main-thread"
        self.suspended_tid = main_tid
        return True

    # -- HTTP
    def get(self, path: str, timeout: float = 30):
        return self.session.get(self.base + path, timeout=timeout)

    def post(self, path: str, **kw):
        timeout = kw.pop("timeout", 180)
        return self.session.post(self.base + path, timeout=timeout, **kw)

    def drop(self) -> None:
        try:
            self.session.close()
        except Exception:
            pass

    def stop(self, quiet: bool = False) -> bool:
        """终止进程并确认端口关闭。返回是否干净。"""
        if self.proc is None:
            return True
        pid = self.proc.pid
        self.proc.kill() if self.proc.poll() is None else None
        try:
            self.proc.wait(timeout=10)
        except Exception:
            pass
        alive = kill_pid_tree(pid)
        deadline = time.time() + 12
        while time.time() < deadline and port_open(self.port):
            time.sleep(0.2)
        clean = not port_open(self.port) and not alive
        if not quiet:
            self.log.write(f"  [holder] 停止 pid={pid} mode={self.mode} "
                           f"clean={clean} leftover={alive}")
        self.drop()
        self.proc = None
        return clean


# --------------------------------------------------------------------------- 环境探测

START_MENU_LNK = Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs" / f"{APP_NAME}.lnk"
DESKTOP_LNK = Path(os.environ.get("USERPROFILE", "")) / "Desktop" / f"{APP_NAME}.lnk"
REAL_INSTALL_DIR = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / APP_NAME


def probe_system_install_capability(evdir: Path) -> dict:
    """探测当前会话能否写 HKCU / 开始菜单（安装器需要），并记录现有安装。"""
    info: dict = {"integrity": "", "registry_write": None, "startmenu_write": None,
                  "existing_install": None, "existing_reg": None}
    who = run_cmd(["whoami", "/groups"], timeout=30)
    m = re.search(r"(Low|Medium|High|System)\s+Mandatory Level", who["out"], re.I)
    info["integrity"] = m.group(1).lower() if m else "unknown"

    if winreg:
        try:
            k = winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\__ov_qa_probe")
            winreg.SetValueEx(k, "x", 0, winreg.REG_SZ, "1")
            winreg.CloseKey(k)
            info["registry_write"] = True
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, r"Software\__ov_qa_probe")
        except Exception as e:  # noqa: BLE001
            info["registry_write"] = f"denied: {e.__class__.__name__}"

    probe = START_MENU_LNK.parent / f"__ov_qa_probe_{os.getpid()}.txt"
    try:
        probe.write_text("x", encoding="utf-8")
        probe.unlink(missing_ok=True)
        info["startmenu_write"] = True
    except Exception as e:  # noqa: BLE001
        info["startmenu_write"] = f"denied: {e.__class__.__name__}"

    if REAL_INSTALL_DIR.exists():
        exe = REAL_INSTALL_DIR / EXE_NAME
        info["existing_install"] = {
            "dir": str(REAL_INSTALL_DIR),
            "exe_sha256": sha256(exe) if exe.is_file() else "",
        }
    if winreg:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as k:
                def q(name):
                    try:
                        return winreg.QueryValueEx(k, name)[0]
                    except OSError:
                        return ""
                info["existing_reg"] = {
                    "InstallLocation": q("InstallLocation"),
                    "UninstallString": q("UninstallString"),
                    "DisplayVersion": q("DisplayVersion"),
                    "DisplayName": q("DisplayName"),
                }
        except OSError:
            info["existing_reg"] = None
    for p in (START_MENU_LNK, DESKTOP_LNK):
        if p.is_file():
            info.setdefault("shortcuts", {})[str(p)] = sha256(p)
    write_json(evdir / "env-install-capability.json", info)
    return info


def backup_real_environment(evdir: Path, info: dict, log: Tee) -> dict:
    """沙箱外执行安装器前：备份真实卸载注册项与快捷方式。"""
    bak = evdir / "system-backup"
    bak.mkdir(parents=True, exist_ok=True)
    out = {"reg_backup": "", "shortcuts": {}, "had_install": bool(info.get("existing_reg"))}
    key = "HKCU\\" + UNINSTALL_KEY
    dst = bak / "uninstall-key.reg"
    r = run_cmd(["reg", "export", key, str(dst), "/y"], timeout=60)
    if r["rc"] == 0 and dst.is_file():
        out["reg_backup"] = str(dst)
        log.write(f"  [backup] 卸载注册项已备份 → {dst}")
    else:
        log.write(f"  [backup] 卸载注册项不可导出（可能未安装）：rc={r['rc']} {r['err'][:120]}")
    for p in (START_MENU_LNK, DESKTOP_LNK):
        if p.is_file():
            d = bak / p.name
            shutil.copy2(p, d)
            out["shortcuts"][str(p)] = str(d)
            log.write(f"  [backup] 快捷方式已备份 → {d}")
    write_json(evdir / "system-backup.json", out)
    return out


def restore_real_environment(evdir: Path, backup: dict, info: dict, log: Tee) -> dict:
    """还原真实卸载注册项与快捷方式，并核对 InstallLocation 与备份一致。"""
    result = {"reg_restored": None, "shortcuts_restored": {}, "ok": True, "detail": ""}
    if backup.get("reg_backup"):
        r = run_cmd(["reg", "import", backup["reg_backup"]], timeout=60)
        result["reg_restored"] = r["rc"] == 0
        if r["rc"] != 0:
            result["ok"] = False
            result["detail"] += f"reg import rc={r['rc']} {r['err'][:200]}; "
    elif backup.get("had_install"):
        result["ok"] = False
        result["detail"] += "原有安装存在但未备份成功; "
    for target, src in (backup.get("shortcuts") or {}).items():
        try:
            shutil.copy2(src, target)
            result["shortcuts_restored"][target] = True
        except Exception as e:  # noqa: BLE001
            result["ok"] = False
            result["shortcuts_restored"][target] = False
            result["detail"] += f"恢复快捷方式失败 {target}: {e}; "
    # 核对
    if info.get("existing_reg") and winreg:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as k:
                loc = winreg.QueryValueEx(k, "InstallLocation")[0]
            expect = info["existing_reg"].get("InstallLocation") or ""
            if loc and loc.rstrip("\\").lower() == expect.rstrip("\\").lower():
                log.write("  [restore] 卸载注册项已还原，InstallLocation 与备份一致")
            else:
                result["ok"] = False
                result["detail"] += f"还原后 InstallLocation={loc!r} 期望 {expect!r}; "
        except OSError as e:
            result["ok"] = False
            result["detail"] += f"还原后读不到卸载注册项：{e}; "
    write_json(evdir / "system-restore.json", result)
    return result


# --------------------------------------------------------------------------- 安装器帮助


def reg_query(name: str):
    if not winreg:
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def reg_exists() -> bool:
    if not winreg:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY):
            return True
    except OSError:
        return False


def shortcut_target(path: Path) -> str:
    """读 .lnk 的 TargetPath；PowerShell COM 失败时退化为二进制探测。"""
    if not path.is_file():
        return ""
    ps = ("$ErrorActionPreference='Stop';$s=(New-Object -ComObject WScript.Shell)."
          f"CreateShortcut('{str(path).replace(chr(39), chr(39) * 2)}');"
          "Write-Output $s.TargetPath")
    r = run_cmd(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], timeout=60)
    target = r["out"].strip()
    if r["rc"] == 0 and target:
        return target
    # 退化：.lnk 里目标路径以 UTF-16LE 存一份，按盘符/UNC + .exe 抽取
    try:
        text = path.read_bytes().decode("utf-16-le", "ignore")
        m = re.search(r"(?:[A-Za-z]:\\|\\\\)[^\x00\r\n<>|]{3,200}?\.exe", text, re.I)
        if m:
            return m.group(0)
    except Exception:
        pass
    return ""


def app_tree_ok(dir_: Path, version: str, log: Tee) -> tuple[bool, str]:
    """安装目录结构检查。"""
    problems = []
    exe = dir_ / EXE_NAME
    if not exe.is_file():
        problems.append(f"缺 {EXE_NAME}")
    if not (dir_ / "_internal" / "web" / "index.html").is_file():
        problems.append("缺 _internal\\web\\index.html")
    for dll in ("python312.dll",):
        if not (dir_ / "_internal" / dll).is_file():
            problems.append(f"缺 _internal\\{dll}")
    if not (dir_ / "unins000.exe").is_file():
        problems.append("缺 unins000.exe（卸载程序）")
    if at_least(version, "1.1.0") and not (dir_ / "使用说明-先读我.txt").is_file():
        problems.append("缺 使用说明-先读我.txt")
    n = sum(1 for _ in dir_.rglob("*"))
    if n < 150:
        problems.append(f"文件数异常少：{n}")
    return (not problems, "; ".join(problems) + f"（文件/目录数 {n}）")


def diagnose(holder_exe: Path, port: int, evfile: Path, log: Tee) -> dict:
    """运行 exe --diagnose（OV_NO_DIALOG=1），返回解析后的键值。"""
    env = dict(os.environ)
    env.update({"OV_NO_DIALOG": "1", "OV_PORT": str(port), "OV_WINDOW_MODE": "browser"})
    r = run_cmd([str(holder_exe), "--diagnose"], timeout=180,
                cwd=holder_exe.parent, env=env)
    diag = holder_exe.parent / "logs" / "diagnose.txt"
    text = read_text(diag) if diag.is_file() else ""
    if text:
        shutil.copy2(diag, evfile)
    lines = {}
    for line in text.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            lines[k.strip()] = v.strip()
    lines["_rc"] = r["rc"]
    lines["_raw"] = text
    lines["_diag_path"] = str(diag)
    log.write(f"  [diagnose] rc={r['rc']} path={diag} exists={diag.is_file()}")
    return lines


def check_diagnose(diag: dict, version: str, evname: str) -> tuple[bool, str]:
    problems = []
    if diag.get("打包态") != "True":
        problems.append(f"打包态={diag.get('打包态')!r}")
    if diag.get("前端 dist 存在") != "True":
        problems.append(f"前端 dist 存在={diag.get('前端 dist 存在')!r}")
    if diag.get("index.html 存在") != "True":
        problems.append(f"index.html 存在={diag.get('index.html 存在')!r}")
    if diag.get("app.main 导入") != "OK":
        problems.append(f"app.main 导入={diag.get('app.main 导入')!r}")
    ocr = diag.get("OCR 引擎模块", "")
    if ocr and not str(ocr).startswith("OK"):
        problems.append(f"OCR 引擎模块={ocr!r}")
    providers = diag.get("onnxruntime providers", "")
    if "CPUExecutionProvider" not in str(providers):
        problems.append(f"onnxruntime providers={providers!r}")
    if at_least(version, "1.1.0"):
        v = diag.get("版本") or diag.get("版本号") or diag.get("app_version") or ""
        if not v:
            problems.append("缺 版本 行")
        elif ver_tuple(v) != ver_tuple(version):
            problems.append(f"版本={v!r} 期望 {version}")
    detail = ("; ".join(problems) if problems else "关键项全部正常") + f"（证据 {evname}）"
    return (not problems, detail)


# --------------------------------------------------------------------------- HTTP 验收流程


def poll_task(app: AppHolder, tid: str, timeout: float = 600) -> dict:
    end = time.time() + timeout
    last: dict = {}
    while time.time() < end:
        r = app.get(f"/api/tasks/{tid}", timeout=30)
        if r.status_code != 200:
            raise RuntimeError(f"查询任务失败 HTTP {r.status_code}: {r.text[:200]}")
        last = r.json()
        if last.get("status") not in ("queued", "running"):
            return last
        time.sleep(0.2)
    raise RuntimeError(f"任务 {tid} 超时；最后状态={last.get('status')}")


def submit(app: AppHolder, target: str, *, source_folder: Path | None = None,
           options: dict | None = None, files: dict | None = None) -> requests.Response:
    data = {"target": target, "options": json.dumps(options or {}, ensure_ascii=False)}
    if source_folder is not None:
        data["source_folder"] = str(source_folder)
    return app.post("/api/tasks", data=data, files=files, timeout=120)


def pdf_report(path: Path) -> dict:
    info = {"pages": None, "text": "", "zh": 0, "size": path.stat().st_size if path.is_file() else 0}
    if not path.is_file() or pymupdf is None:
        return info
    try:
        doc = pymupdf.open(str(path))
        try:
            info["pages"] = doc.page_count
            text = "".join(p.get_text() for p in doc)
            info["text"] = text
            info["zh"] = sum(1 for c in text if "\u4e00" <= c <= "\u9fff")
        finally:
            doc.close()
    except Exception as e:  # noqa: BLE001
        info["error"] = f"{type(e).__name__}: {e}"
    return info


def functional_suite(app: AppHolder, version: str, work: Path, ev: Path,
                     rec: Recorder, log: Tee) -> None:
    """打包版服务的功能冒烟（绿色版或安装版共用）。"""
    stage = work / "stage"
    if stage.exists():
        shutil.rmtree(stage, ignore_errors=True)
    # work = <repo>/.tmp/delivery/<run>，样张在 <repo>/backend/data/samples
    repo = work.parents[2] if len(work.parents) > 2 else work
    samples = repo / "backend" / "data" / "samples"
    dirs = {
        "image": stage / "in_image", "split": stage / "in_split",
        "pdf": stage / "in_pdf", "bad": stage / "in_bad",
        "out": stage / "out",
    }
    for d in dirs.values():
        d.mkdir(parents=True, exist_ok=True)
    shutil.copy2(samples / "sample1.png", dirs["image"] / "sample1.png")
    shutil.copy2(samples / "sample2.png", dirs["image"] / "sample2.png")
    for i in range(1, 5):
        shutil.copy2(samples / "archive" / f"scan_{i:03d}.png",
                     dirs["split"] / f"scan_{i:03d}.png")

    # G03 /api/system
    try:
        r = app.get("/api/system")
        sysj = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        write_json(ev / "api-system.json", sysj)
        ok = r.status_code == 200 and "onnx_providers" in sysj
        detail = f"HTTP {r.status_code}"
        if at_least(version, "1.1.0"):
            appver = sysj.get("app_version")
            frozen = sysj.get("frozen")
            ok = ok and ver_tuple(appver or "") == ver_tuple(version) and frozen is True
            detail += f" app_version={appver!r} frozen={frozen!r}"
        else:
            detail += f"（1.0.0 无 app_version 字段，keys={list(sysj)[:6]}）"
        rec.add("G03", "/api/system（版本/引擎信息）", "PASS" if ok else "FAIL",
                detail, str(ev / "api-system.json"))
    except Exception as e:  # noqa: BLE001
        rec.add("G03", "/api/system（版本/引擎信息）", "FAIL", f"{type(e).__name__}: {e}",
                str(ev / "api-system.json"))

    # G04 前端
    try:
        r = app.get("/", timeout=30)
        evf = ev / "index.html"
        evf.write_text(r.text, encoding="utf-8")
        ok = r.status_code == 200 and 'id="root"' in r.text
        rec.add("G04", "前端 index.html 可访问（同端口托管）", "PASS" if ok else "FAIL",
                f"HTTP {r.status_code} len={len(r.text)}", str(evf))
    except Exception as e:  # noqa: BLE001
        rec.add("G04", "前端 index.html 可访问（同端口托管）", "FAIL",
                f"{type(e).__name__}: {e}", "")

    # G05 其它只读接口
    try:
        r1 = app.get("/api/engines")
        r2 = app.get("/api/tasks")
        write_json(ev / "api-engines.json", r1.json() if r1.status_code == 200 else {})
        write_json(ev / "api-tasks-empty.json", r2.json() if r2.status_code == 200 else {})
        ok = r1.status_code == 200 and r2.status_code == 200 and isinstance(r2.json(), list)
        rec.add("G05", "/api/engines、/api/tasks 可访问", "PASS" if ok else "FAIL",
                f"engines={r1.status_code} tasks={r2.status_code}", str(ev))
    except Exception as e:  # noqa: BLE001
        rec.add("G05", "/api/engines、/api/tasks 可访问", "FAIL",
                f"{type(e).__name__}: {e}", "")

    # G06 image2pdf（样张 2 页 → 双层 PDF）
    try:
        t0 = time.time()
        r = submit(app, "image2pdf", source_folder=dirs["image"], options={
            "merge": True, "output_format": "searchable", "auto_rotate": False,
            "skip_existing": False, "overwrite": True, "dpi": 200,
            "output_dir": str(dirs["out"] / "image2pdf"),
        })
        tid = r.json().get("task_id") if r.status_code == 200 else ""
        det = poll_task(app, tid) if tid else {}
        pdf = dirs["out"] / "image2pdf" / "in_image.pdf"
        info = pdf_report(pdf)
        evf = ev / "image2pdf.pdf"
        if pdf.is_file():
            shutil.copy2(pdf, evf)
        ok = (r.status_code == 200 and det.get("status") == "done"
              and info.get("pages") == 2 and info.get("zh", 0) >= 10)
        rec.add("G06", "image2pdf：2 页样张 → 双层 PDF + 中文可搜索文本层",
                "PASS" if ok else "FAIL",
                f"{time.time() - t0:.1f}s status={det.get('status')} pages={info.get('pages')} "
                f"zh={info.get('zh')} err={det.get('error') or info.get('error') or ''}",
                str(evf if evf.is_file() else ev))
        if pdf.is_file():
            shutil.copy2(pdf, dirs["pdf"] / "in_image.pdf")
    except Exception as e:  # noqa: BLE001
        rec.add("G06", "image2pdf：2 页样张 → 双层 PDF + 中文可搜索文本层", "FAIL",
                f"{type(e).__name__}: {e}", "")

    # G07 pdf2png
    try:
        t0 = time.time()
        r = submit(app, "pdf2png", source_folder=dirs["pdf"], options={
            "auto_rotate": False, "dpi": 150,
            "output_dir": str(dirs["out"] / "pdf2png"),
        })
        tid = r.json().get("task_id") if r.status_code == 200 else ""
        det = poll_task(app, tid) if tid else {}
        pngs = sorted((dirs["out"] / "pdf2png").glob("in_image/p*.png"))
        ok = (r.status_code == 200 and det.get("status") == "done"
              and len(pngs) == 2 and all(p.stat().st_size > 1000 for p in pngs))
        for p in pngs[:2]:
            shutil.copy2(p, ev / p.name)
        rec.add("G07", "pdf2png：2 页 PDF → 每个 PDF 一个文件夹、逐页 PNG",
                "PASS" if ok else "FAIL",
                f"{time.time() - t0:.1f}s status={det.get('status')} "
                f"png={[(p.parent.name + '/' + p.name, p.stat().st_size) for p in pngs]} "
                f"err={det.get('error') or ''}",
                str(ev))
    except Exception as e:  # noqa: BLE001
        rec.add("G07", "pdf2png：2 页 PDF → 逐页 PNG", "FAIL",
                f"{type(e).__name__}: {e}", "")

    # G08 split_merge（2 件 + 卷内目录 + 案卷合并）
    try:
        rows = [
            {"volume_no": "卷01", "file_no": "001", "page_spec": "1-2", "title": "测试件一"},
            {"volume_no": "卷01", "file_no": "002", "page_spec": "3-4", "title": "测试件二"},
        ]
        t0 = time.time()
        r = submit(app, "split_merge", source_folder=dirs["split"], options={
            "rows": rows, "output_format": "searchable", "auto_rotate": False,
            "dpi": 200, "layout": "by_volume", "merge_volume": True,
            "export_catalog": True, "skip_existing": False, "overwrite": True,
            "output_dir": str(dirs["out"] / "split"),
        })
        tid = r.json().get("task_id") if r.status_code == 200 else ""
        det = poll_task(app, tid) if tid else {}
        vol = dirs["out"] / "split" / "卷01"
        expected = {
            "001_测试件一.pdf": 2, "002_测试件二.pdf": 2, "卷01_案卷.pdf": 4,
        }
        infos = {}
        for name, pages in expected.items():
            p = vol / name
            info = pdf_report(p)
            infos[name] = info
            if p.is_file():
                shutil.copy2(p, ev / name)
        xlsx_ok = ((dirs["out"] / "split" / "_卷内目录.xlsx").is_file()
                   and (dirs["out"] / "split" / "_分件清单.xlsx").is_file())
        arch = det.get("archive") or {}
        ok = (r.status_code == 200 and det.get("status") == "done"
              and arch.get("items") == 2 and arch.get("pages") == 4
              and all(infos[n].get("pages") == pg and infos[n].get("zh", 0) >= 5
                      for n, pg in expected.items())
              and xlsx_ok)
        rec.add("G08", "split_merge：4 页 → 2 件双层 PDF + 案卷合并 + 卷内目录",
                "PASS" if ok else "FAIL",
                f"{time.time() - t0:.1f}s status={det.get('status')} archive={arch} "
                f"pages={ {k: v.get('pages') for k, v in infos.items()} } xlsx={xlsx_ok} "
                f"err={det.get('error') or ''}", str(ev))
    except Exception as e:  # noqa: BLE001
        rec.add("G08", "split_merge：4 页 → 2 件双层 PDF + 案卷合并 + 卷内目录", "FAIL",
                f"{type(e).__name__}: {e}", "")

    # G09 错误：不存在源目录 → 400 中文（/api/scan 与 /api/tasks 两条入口）
    try:
        missing = stage / "不存在的目录"
        r1 = app.post("/api/scan", json={"folder": str(missing)})
        r2 = submit(app, "image2pdf", source_folder=missing)
        write_json(ev / "error-missing-folder.json", {
            "scan": {"status": r1.status_code, "body": r1.text[:800]},
            "tasks": {"status": r2.status_code, "body": r2.text[:800]},
        })
        ok = (r1.status_code == 400 and "目录不存在" in r1.text
              and r2.status_code == 400 and "目录不存在" in r2.text)
        rec.add("G09", "不存在源目录 → HTTP 400 且中文说明", "PASS" if ok else "FAIL",
                f"scan={r1.status_code} tasks={r2.status_code}",
                str(ev / "error-missing-folder.json"))
    except Exception as e:  # noqa: BLE001
        rec.add("G09", "不存在源目录 → HTTP 400 且中文说明", "FAIL",
                f"{type(e).__name__}: {e}", "")

    # G10 错误：损坏图像 → 任务 error + 日志原因 + 队列回落
    try:
        badpng = b"this is not an image at all"
        r = submit(app, "image2pdf", files={"files": ("bad.png", badpng, "application/octet-stream")},
                   options={"output_format": "searchable", "auto_rotate": False,
                            "output_dir": str(dirs["out"] / "bad_input")})
        tid = r.json().get("task_id") if r.status_code == 200 else ""
        det = poll_task(app, tid, timeout=180) if tid else {}
        ferr = ""
        if det.get("files"):
            ferr = det["files"][0].get("error") or ""
        terr = det.get("error") or ""
        logtxt = ""
        if tid:
            lr = app.get(f"/api/tasks/{tid}/log")
            logtxt = lr.text if lr.status_code == 200 else ""
        evf = ev / "error-corrupt-input.json"
        write_json(evf, {"task": det, "task_log": logtxt[-3000:]})
        qd = app.get("/api/metrics").json().get("queue_depth")
        # 验收口径（Lead 确认）：任务 status=error、任务级 error 非空且中文、
        # 日志含失败文件名、队列深度回落；文件级原因也应可读。
        t_zh = bool(re.search(r"[\u4e00-\u9fff]", terr))
        log_has_name = "bad.png" in logtxt
        log_has_reason = bool(terr) and (terr[:12] in logtxt or "图片文件损坏" in logtxt)
        core_ok = (r.status_code == 200 and det.get("status") == "error"
                   and bool(terr) and t_zh and log_has_name and log_has_reason and qd == 0)
        f_ok = bool(ferr) and bool(re.search(r"[\u4e00-\u9fff]", ferr))
        ok = core_ok and f_ok
        status = "PASS" if ok else "FAIL"
        detail = (f"status={det.get('status')} task.error={terr[:80]!r} "
                  f"file.error={ferr[:60]!r} queue_depth={qd} "
                  f"log_has_filename={log_has_name} log_has_reason={log_has_reason} "
                  f"log_len={len(logtxt)}")
        if not ok:
            missing = []
            if not terr:
                missing.append("任务级 error 为空")
            if terr and not t_zh:
                missing.append("任务级 error 非中文")
            if not log_has_name:
                missing.append("导出日志无失败文件名")
            if not log_has_reason:
                missing.append("导出日志无失败原因")
            if not f_ok:
                missing.append("文件级原因缺失/非中文")
            detail += "；" + "、".join(missing)
        rec.add("G10", "损坏图像 → 任务 error + 任务级中文原因 + 日志含文件名/原因 + 队列回落",
                status, detail, str(evf))
    except Exception as e:  # noqa: BLE001
        rec.add("G10", "损坏图像 → 任务 error + 日志原因 + 队列回落", "FAIL",
                f"{type(e).__name__}: {e}", "")

    # G11 错误：输出目录不可用（被同名文件占用）
    try:
        blocker = stage / "输出位置是文件"
        blocker.write_text("x", encoding="utf-8")
        r = submit(app, "image2pdf", source_folder=dirs["image"],
                   options={"output_format": "searchable", "auto_rotate": False,
                            "output_dir": str(blocker)})
        tid = r.json().get("task_id") if r.status_code == 200 else ""
        det = poll_task(app, tid, timeout=180) if tid else {}
        reason = det.get("error") or ""
        evf = ev / "error-output-dir.json"
        write_json(evf, det)
        qd = app.get("/api/metrics").json().get("queue_depth")
        ok = (r.status_code == 200 and det.get("status") == "error"
              and reason and re.search(r"[\u4e00-\u9fff]", reason) and qd == 0)
        rec.add("G11", "输出目录被文件占用 → 任务 error + 中文原因 + 队列回落",
                "PASS" if ok else "FAIL",
                f"status={det.get('status')} reason={reason[:100]!r} queue_depth={qd}",
                str(evf))
    except Exception as e:  # noqa: BLE001
        rec.add("G11", "输出目录被文件占用 → 任务 error 且中文原因", "FAIL",
                f"{type(e).__name__}: {e}", "")

    # G12 错误：输出盘不存在
    try:
        r = submit(app, "image2pdf", source_folder=dirs["image"],
                   options={"output_format": "searchable", "auto_rotate": False,
                            "output_dir": "Z:\\ov-qa-nope\\out"})
        tid = r.json().get("task_id") if r.status_code == 200 else ""
        det = poll_task(app, tid, timeout=180) if tid else {}
        reason = det.get("error") or ""
        evf = ev / "error-output-drive.json"
        write_json(evf, det)
        qd = app.get("/api/metrics").json().get("queue_depth")
        ok = (r.status_code == 200 and det.get("status") == "error"
              and reason and re.search(r"[\u4e00-\u9fff]", reason) and qd == 0)
        rec.add("G12", "输出盘不存在 → 任务 error + 中文原因 + 队列回落",
                "PASS" if ok else "FAIL",
                f"status={det.get('status')} reason={reason[:100]!r} queue_depth={qd}",
                str(evf))
    except Exception as e:  # noqa: BLE001
        rec.add("G12", "输出盘不存在 → 任务 error 且中文原因", "FAIL",
                f"{type(e).__name__}: {e}", "")


# --------------------------------------------------------------------------- 单文件 preflight


def run_exe_probe(exe: Path, cwd: Path, timeout: float = 12,
                  port: int = 8124) -> dict:
    """带超时运行 exe：进程被弹窗卡住时记录窗口标题/文本并结束，不阻塞验收。"""
    env = dict(os.environ)
    env.update({"OV_NO_DIALOG": "1", "OV_PORT": str(port)})
    p = subprocess.Popen([str(exe)], cwd=str(cwd), env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    end = time.time() + timeout
    exited = False
    while time.time() < end:
        if p.poll() is not None:
            exited = True
            break
        time.sleep(0.1)
    titles = window_titles(p.pid)
    dialogs = window_texts(p.pid) if not exited else []
    if not exited:
        kill_pid_tree(p.pid)
        try:
            p.wait(timeout=10)
        except Exception:
            pass
    out = b""
    err = b""
    try:
        out, err = p.communicate(timeout=5)
    except Exception:
        pass
    return {
        "exited": exited,
        "rc": p.returncode,
        "titles": titles,
        "dialog_texts": dialogs,
        "stdout": (out or b"").decode("utf-8", "replace"),
        "stderr": (err or b"").decode("utf-8", "replace"),
    }


def _hardlink_tree(src: Path, dst: Path) -> None:
    """同一卷内用硬链接复制目录（300MB 的 _internal 秒级完成）。"""
    shutil.copytree(src, dst, copy_function=os.link)


def _bootloader_boundary_documented(cfg: "Config", app_dir: Path) -> bool:
    """分发文档是否已明确写出「单独拷 exe 会报 Failed to load Python DLL」。"""
    texts = [read_text(cfg.artifacts.get("readme", Path()))]
    for name in ("使用说明-先读我.txt", "交付包目录说明.md"):
        p = app_dir / name
        if p.is_file():
            texts.append(read_text(p))
    return any("Failed to load Python DLL" in t or "单独拷" in t and "_internal" in t
               and ("无法" in t or "报错" in t) for t in texts)


def preflight_checks(green_dir: Path, work: Path, ev: Path,
                     seq: str) -> list[tuple]:
    """“缺 _internal / 缺前端资源”的启动前检查（返回用例元组列表）。

    A. 只拷 exe（缺 _internal）：产品宣称 launcher preflight 给中文提示；
       实际 PyInstaller onedir bootloader 先失败——记录真实行为（弹窗标题/文本/退出码/无日志）。
    B. exe + _internal 但缺 web\\index.html：preflight 可达，应写 crash.log 中文原因、退出码 2。
    """
    cases: list[tuple] = []
    # ---- A 只拷 exe
    one = work / f"exe-only-{seq}"
    if one.exists():
        shutil.rmtree(one, ignore_errors=True)
    one.mkdir(parents=True, exist_ok=True)
    dst = one / EXE_NAME
    shutil.copy2(green_dir / EXE_NAME, dst)
    r = run_exe_probe(dst, one, timeout=10)
    crash = one / "logs" / "crash.log"
    text = read_text(crash) if crash.is_file() else ""
    evf = ev / f"preflight-exe-only-{seq}.json"
    write_json(evf, {
        "probe": {k: r[k] for k in ("exited", "rc", "titles", "dialog_texts")},
        "crash_exists": crash.is_file(),
        "crash_text": text,
    })
    ok = (r["exited"] and r["rc"] == 2 and crash.is_file()
          and "缺少 _internal 目录" in text)
    detail = (f"exited={r['exited']} rc={r['rc']} 窗口标题={r['titles']} "
              f"crash.log={crash.is_file()} 中文错误={'缺少 _internal 目录' in text}")
    if not ok:
        dlg = " / ".join((r.get("dialog_texts") or [])[:2])[:160]
        if dlg:
            detail += f"；bootloader 弹窗文本={dlg!r}"
        detail += "（launcher preflight 未执行：缺 _internal 时 Python 无法启动）"
    cases.append(("G02e1", "只拷 exe（缺 _internal）→ 明确中文错误 + 退出码 2",
                  "PASS" if ok else "FAIL", detail, str(evf)))
    # ---- B 缺前端资源（preflight 可达）
    nw = work / f"exe-no-web-{seq}"
    if nw.exists():
        shutil.rmtree(nw, ignore_errors=True)
    try:
        _hardlink_tree(green_dir / "_internal", nw / "_internal")
        shutil.copy2(green_dir / EXE_NAME, nw / EXE_NAME)
        idx = nw / "_internal" / "web" / "index.html"
        if idx.is_file():
            idx.unlink()
        r2 = run_exe_probe(nw / EXE_NAME, nw, timeout=30)
        crash2 = nw / "logs" / "crash.log"
        text2 = read_text(crash2) if crash2.is_file() else ""
        evf2 = ev / f"preflight-no-web-{seq}.json"
        write_json(evf2, {"probe": {k: r2[k] for k in ("exited", "rc", "titles", "dialog_texts")},
                          "crash_exists": crash2.is_file(), "crash_text": text2})
        if crash2.is_file():
            shutil.copy2(crash2, ev / f"crash-no-web-{seq}.log")
        ok2 = (r2["exited"] and r2["rc"] == 2 and crash2.is_file()
               and "前端资源缺失" in text2)
        cases.append(("G02e2", "缺 _internal\\web\\index.html → launcher 中文错误 + 退出码 2",
                      "PASS" if ok2 else "FAIL",
                      f"exited={r2['exited']} rc={r2['rc']} crash.log={crash2.is_file()} "
                      f"中文错误={'前端资源缺失' in text2}",
                      str(evf2)))
    finally:
        shutil.rmtree(nw, ignore_errors=True)
    return cases


# --------------------------------------------------------------------------- 安装器用例


def run_installer_suite(cfg: "Config", rec: Recorder, ev: Path, work: Path,
                        log: Tee, target: str, artifacts: dict,
                        env_info: dict) -> None:
    """安装 / 升级 / 卸载全流程（仅 --allow-system-install 且环境允许时执行）。"""
    installer = artifacts.get("installer")
    if not installer:
        rec.add("I00", "安装包产物存在", "FAIL", f"找不到 {APP_NAME}_Setup_{target}.exe", "")
        return
    install_dir = work / "install"
    if install_dir.exists():
        shutil.rmtree(install_dir, ignore_errors=True)
    if not str(install_dir.resolve()).lower().startswith(str((cfg.repo / ".tmp").resolve()).lower()):
        rec.add("I00", "安装目录隔离在 .tmp 下", "FAIL", str(install_dir), "")
        return

    backup = backup_real_environment(ev, env_info, log)
    try:
        _install_flow(cfg, rec, ev, work, log, target, artifacts, install_dir, backup)
    finally:
        # 无论成败都还原真实环境
        restored = restore_real_environment(ev, backup, env_info, log)
        if env_info.get("existing_reg"):
            rec.add("I90", "真实安装环境已还原（卸载注册项/快捷方式）",
                    "PASS" if restored.get("ok") else "FAIL",
                    restored.get("detail") or "与备份一致", str(ev / "system-restore.json"))
        else:
            rec.add("I90", "真实安装环境已还原（卸载注册项/快捷方式）",
                    "PASS" if restored.get("ok") else "FAIL",
                    restored.get("detail") or "本机原先没有同类安装，无需还原",
                    str(ev / "system-restore.json"))


def _install_one(installer: Path, install_dir: Path, log_path: Path, log: Tee) -> dict:
    r = run_cmd([installer, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
                 f"/DIR={install_dir}", f"/LOG={log_path}"], timeout=1200)
    log.write(f"  [installer] {installer.name} rc={r['rc']} {r['secs']}s log={log_path}")
    return r


def _uninstall_one(install_dir: Path, log_path: Path, log: Tee) -> dict:
    un = install_dir / "unins000.exe"
    if not un.is_file():
        log.write("  [uninstaller] 缺少 unins000.exe，跳过")
        return {"rc": -2, "out": "", "err": "unins000.exe 不存在", "secs": 0.0,
                "cmd": str(un)}
    r = run_cmd([un, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
                 f"/LOG={log_path}"], timeout=600)
    log.write(f"  [uninstaller] rc={r['rc']} {r['secs']}s log={log_path}")
    return r


def _install_flow(cfg: "Config", rec: Recorder, ev: Path, work: Path, log: Tee,
                  target: str, artifacts: dict, install_dir: Path,
                  backup: dict) -> None:
    installer = artifacts["installer"]
    old_installer = artifacts.get("installer_1_0_0")
    ev_inst = ev / "installer"
    ev_inst.mkdir(parents=True, exist_ok=True)

    # I02：1.1.0 验收时先装 1.0.0（升级链路起点）；1.0.0 验收时直接装目标版本
    base_ver = "1.0.0"
    if at_least(target, "1.1.0"):
        if not old_installer:
            rec.add("I02", "安装 1.0.0（升级起点）", "BLOCKED",
                    "缺 release\\installer\\OV双层PDF转换器_Setup_1.0.0.exe（升级验收需要）", "")
            return
        log1 = ev_inst / "install-1.0.0.log"
        r = _install_one(old_installer, install_dir, log1, log)
        ok = r["rc"] == 0 and app_tree_ok(install_dir, base_ver, log)[0]
        rec.add("I02", "静默安装 1.0.0 到独立目录（升级起点）", "PASS" if ok else "FAIL",
                f"rc={r['rc']} {r['secs']}s {app_tree_ok(install_dir, base_ver, log)[1]}",
                str(log1))
        if not ok or not (install_dir / EXE_NAME).is_file():
            return
        # 升级前写入用户配置 + 标记
        data = install_dir / "data"
        data.mkdir(parents=True, exist_ok=True)
        cfg_json = data / "config.json"
        marker = str(work / "out-upgrade")
        cfg_json.write_text(json.dumps(
            {"output_dir": marker, "engine": "auto", "qa_marker": "upgrade-keep"},
            ensure_ascii=False, indent=2), encoding="utf-8")
        (data / "qa-upgrade-marker.txt").write_text("keep-me", encoding="utf-8")
        cfg_sha = sha256(cfg_json)
        exe_before = sha256(install_dir / EXE_NAME)
        # I03：1.0.0 快捷方式 + 卸载注册项
        _check_shortcuts_and_reg(rec, "I03", base_ver, install_dir, log, ev_inst,
                                 expect_desktop=False)
        # I04：1.0.0 diagnose
        d_old = diagnose(install_dir / EXE_NAME, cfg.port, ev_inst / "diagnose-1.0.0.txt", log)
        ok4, detail4 = check_diagnose(d_old, base_ver, "diagnose-1.0.0.txt")
        rec.add("I04", "安装版 1.0.0 --diagnose 关键项", "PASS" if ok4 else "FAIL",
                detail4, str(ev_inst / "diagnose-1.0.0.txt"))
        # I05：运行中的 1.0.0 实例 + 覆盖升级（安装器应结束旧实例）
        holder = AppHolder(install_dir / EXE_NAME, cfg.port, work, log, use_server_only=False)
        started = holder.start()
        holder_pid = holder.proc.pid if holder.proc else 0
        log2 = ev_inst / "install-1.1.0.log"
        r2 = _install_one(installer, install_dir, log2, log)
        running_closed = holder_pid and not _pid_alive(holder_pid)
        holder.stop(quiet=True)
        ok5 = (r2["rc"] == 0 and app_tree_ok(install_dir, target, log)[0]
               and (not started or running_closed))
        rec.add("I05", "1.0.0 运行中 → 1.1.0 覆盖升级（旧实例被结束）",
                "PASS" if ok5 else "FAIL",
                f"install_rc={r2['rc']} holder_started={started} old_pid={holder_pid} "
                f"old_pid_closed={running_closed} {app_tree_ok(install_dir, target, log)[1]}",
                str(log2))
        if r2["rc"] != 0:
            return
        if not (install_dir / EXE_NAME).is_file():
            rec.add("I06", "升级后：版本 1.1.0 + data\\config.json 保留 + 程序文件更新",
                    "FAIL", "升级后安装目录缺主程序", str(log2))
            return
        # I06：升级后版本 / 配置保留 / 程序文件更新
        d_new = diagnose(install_dir / EXE_NAME, cfg.port, ev_inst / "diagnose-1.1.0.txt", log)
        ok6a, detail6a = check_diagnose(d_new, target, "diagnose-1.1.0.txt")
        cfg_after = read_text(cfg_json)
        cfg_keep = cfg_json.is_file() and sha256(cfg_json) == cfg_sha and "upgrade-keep" in cfg_after
        exe_after = sha256(install_dir / EXE_NAME)
        exe_changed = exe_before != exe_after
        ok6 = ok6a and cfg_keep and exe_changed
        rec.add("I06", "升级后：版本 1.1.0 + data\\config.json 保留 + 程序文件更新",
                "PASS" if ok6 else "FAIL",
                f"diagnose({detail6a}); config_kept={cfg_keep} exe_changed={exe_changed}",
                str(ev_inst / "diagnose-1.1.0.txt"))
        # I07：升级后快捷方式/卸载注册项
        _check_shortcuts_and_reg(rec, "I07", target, install_dir, log, ev_inst,
                                 expect_desktop=True)
        # I08：安装版 1.1.0 服务接口
        _installed_service_checks(cfg, rec, ev_inst, work, log, target, install_dir)
        # I09：卸载
        unlog = ev_inst / "uninstall.log"
        before_data = (install_dir / "data" / "config.json").is_file()
        r9 = _uninstall_one(install_dir, unlog, log)
        time.sleep(1.5)
        gone = not (install_dir / EXE_NAME).exists()
        internal_gone = not (install_dir / "_internal").exists()
        data_kept = (install_dir / "data" / "config.json").is_file()
        lnk_gone = not START_MENU_LNK.is_file() and not DESKTOP_LNK.is_file()
        reg_gone = not reg_exists()
        ok9 = (r9["rc"] == 0 and gone and internal_gone and data_kept
               and before_data and lnk_gone and reg_gone)
        rec.add("I09", "静默卸载：程序文件/快捷方式/注册项清理，用户 data 保留",
                "PASS" if ok9 else "FAIL",
                f"rc={r9['rc']} exe_gone={gone} internal_gone={internal_gone} "
                f"data_kept={data_kept} shortcuts_gone={lnk_gone} reg_gone={reg_gone}",
                str(unlog))
        return

    # ---- 目标就是 1.0.0（演练）----
    log1 = ev_inst / "install-1.0.0.log"
    r = _install_one(installer, install_dir, log1, log)
    tree_ok, tree_detail = app_tree_ok(install_dir, base_ver, log)
    rec.add("I02", "静默安装 1.0.0 到独立目录", "PASS" if r["rc"] == 0 and tree_ok else "FAIL",
            f"rc={r['rc']} {r['secs']}s {tree_detail}", str(log1))
    if r["rc"] != 0 or not (install_dir / EXE_NAME).is_file():
        return
    _check_shortcuts_and_reg(rec, "I03", target, install_dir, log, ev_inst,
                             expect_desktop=False)
    d = diagnose(install_dir / EXE_NAME, cfg.port, ev_inst / "diagnose.txt", log)
    ok4, d4 = check_diagnose(d, target, "diagnose.txt")
    rec.add("I04", "安装版 1.0.0 --diagnose 关键项", "PASS" if ok4 else "FAIL", d4,
            str(ev_inst / "diagnose.txt"))
    _installed_service_checks(cfg, rec, ev_inst, work, log, target, install_dir)
    unlog = ev_inst / "uninstall.log"
    r9 = _uninstall_one(install_dir, unlog, log)
    time.sleep(1.5)
    ok9 = (r9["rc"] == 0 and not (install_dir / EXE_NAME).exists()
           and not (install_dir / "_internal").exists()
           and not START_MENU_LNK.is_file() and not reg_exists())
    rec.add("I09", "静默卸载：程序文件/快捷方式/注册项清理", "PASS" if ok9 else "FAIL",
            f"rc={r9['rc']} exe_gone={not (install_dir / EXE_NAME).exists()} "
            f"lnk_gone={not START_MENU_LNK.is_file()} reg_gone={not reg_exists()}",
            str(unlog))


def _check_shortcuts_and_reg(rec: Recorder, cid: str, version: str, install_dir: Path,
                             log: Tee, ev: Path, *, expect_desktop: bool) -> None:
    evf = ev / f"shortcuts-reg-{version}.json"
    data = {"start_menu": {"path": str(START_MENU_LNK), "exists": START_MENU_LNK.is_file()},
            "desktop": {"path": str(DESKTOP_LNK), "exists": DESKTOP_LNK.is_file()},
            "reg": {"exists": reg_exists()}}
    if START_MENU_LNK.is_file():
        data["start_menu"]["target"] = shortcut_target(START_MENU_LNK)
    if DESKTOP_LNK.is_file():
        data["desktop"]["target"] = shortcut_target(DESKTOP_LNK)
    reg = {k: reg_query(k) for k in ("DisplayName", "DisplayVersion", "InstallLocation",
                                     "UninstallString")}
    data["reg"].update(reg)
    write_json(evf, data)
    expected_exe = str(install_dir / EXE_NAME)
    ok_start = (data["start_menu"]["exists"]
                and data["start_menu"].get("target", "").lower()
                == expected_exe.lower())
    ok_desk = (data["desktop"]["exists"] == expect_desktop
               and (not expect_desktop or data["desktop"].get("target", "").lower()
                    == expected_exe.lower()))
    ok_reg = (data["reg"]["exists"]
              and ver_tuple(str(reg.get("DisplayVersion") or "")) == ver_tuple(version)
              and str(reg.get("InstallLocation") or "").rstrip("\\").lower()
              == str(install_dir).rstrip("\\").lower()
              and str(reg.get("UninstallString") or "").lower().endswith("unins000.exe\""))
    ok = ok_start and ok_desk and ok_reg
    detail = (f"开始菜单={data['start_menu']['exists']}/target_ok={ok_start} "
              f"桌面={data['desktop']['exists']}/expected={expect_desktop} "
              f"注册项={data['reg']['exists']}/ver={reg.get('DisplayVersion')!r}")
    rec.add(cid, f"快捷方式 + 卸载注册项（{version}）", "PASS" if ok else "FAIL",
            detail, str(evf))


def _installed_service_checks(cfg: "Config", rec: Recorder, ev: Path, work: Path, log: Tee,
                              version: str, install_dir: Path) -> None:
    """安装版服务：/api/system、/api/engines、前端。"""
    holder = AppHolder(install_dir / EXE_NAME, cfg.port, work, log,
                       use_server_only=at_least(version, "1.1.0"))
    cid = "I08" if at_least(version, "1.1.0") else "I05"
    if not holder.start():
        rec.add(cid, "安装版服务启动与接口（/api/system、/api/engines、前端）",
                "FAIL", f"holder 启动失败 mode={holder.mode}", "")
        return
    try:
        sysj = holder.get("/api/system").json()
        write_json(ev / "installed-api-system.json", sysj)
        index = holder.get("/")
        engines = holder.get("/api/engines")
        ok = index.status_code == 200 and engines.status_code == 200
        detail = (f"mode={holder.mode} index={index.status_code} engines={engines.status_code}")
        if at_least(version, "1.1.0"):
            ok = ok and ver_tuple(str(sysj.get("app_version") or "")) == ver_tuple(version)
            detail += f" app_version={sysj.get('app_version')!r}"
        clean = holder.stop()
        ok = ok and clean
        rec.add(cid, "安装版服务启动与接口（/api/system、/api/engines、前端）",
                "PASS" if ok else "FAIL", detail + f" clean_stop={clean}",
                str(ev / "installed-api-system.json"))
    except Exception as e:  # noqa: BLE001
        holder.stop(quiet=True)
        rec.add(cid, "安装版服务启动与接口（/api/system、/api/engines、前端）",
                "FAIL", f"{type(e).__name__}: {e}", "")


# --------------------------------------------------------------------------- 主流程


class Config:
    def __init__(self, args):
        self.args = args
        self.repo = Path(__file__).resolve().parents[2]
        self.release = Path(args.release_dir).resolve() if args.release_dir else self.repo / "release"
        self.port = args.port
        self.allow_install = args.allow_system_install
        self.skip_installer = args.skip_installer
        ts = datetime.now().strftime("%Y%m%d-%H%M%S")
        self.work = (Path(args.workdir).resolve() if args.workdir
                     else self.repo / ".tmp" / "delivery" / ts)
        self.evidence = self.work
        self.keep = args.keep
        self.version = ""
        self.artifacts: dict = {}


def detect_version(cfg: Config) -> str:
    if cfg.args.expect_version:
        return cfg.args.expect_version
    readme = cfg.release / "README.md"
    if readme.is_file():
        m = re.search(r"版本\s*\*\*([0-9][0-9.]*)\*\*", read_text(readme))
        if m:
            return m.group(1)
    installers = sorted((cfg.release / "installer").glob(f"{APP_NAME}_Setup_*.exe"))
    if installers:
        m = re.search(r"_Setup_([0-9][0-9.]*)\.exe$", installers[-1].name)
        if m:
            return m.group(1)
    return "0.0.0"


def collect_artifacts(cfg: Config) -> dict:
    v = cfg.version
    installers = sorted((cfg.release / "installer").glob(f"{APP_NAME}_Setup_*.exe"))
    args = cfg.args
    out = {
        "installer": (Path(args.installer).resolve() if args.installer
                      else cfg.release / "installer" / f"{APP_NAME}_Setup_{v}.exe"),
        "installer_1_0_0": cfg.release / "installer" / f"{APP_NAME}_Setup_1.0.0.exe",
        "green_dir": (Path(args.green_dir).resolve() if args.green_dir
                      else cfg.release / "green" / APP_NAME),
        "zip": (Path(args.zip).resolve() if args.zip
                else cfg.release / "green" / f"{APP_NAME}_{v}.zip"),
        "readme": cfg.release / "README.md",
        "all_installers": [p.name for p in installers],
    }
    return out


def artifacts_group(cfg: Config, rec: Recorder, ev: Path, log: Tee) -> dict:
    a = cfg.artifacts
    v = cfg.version
    # A01 产物齐全
    missing = [k for k in ("installer", "green_dir", "zip", "readme")
               if not Path(a[k]).exists()]
    rec.add("A01", "release/ 交付产物齐全（安装包/绿色目录/zip/README）",
            "PASS" if not missing else "FAIL",
            "缺失: " + ", ".join(missing) if missing else
            f"安装包={a['installer'].name} 绿色目录={a['green_dir'].name} zip={a['zip'].name}",
            str(cfg.release))
    # A02 版本一致性
    problems = []
    if a["installer"].is_file() and v not in a["installer"].name:
        problems.append("安装包文件名版本不符")
    if a["zip"].is_file() and v not in a["zip"].name:
        problems.append("zip 文件名版本不符")
    setup = cfg.repo / "desktop" / "setup.iss"
    if setup.is_file():
        m = re.search(r'#define\s+MyAppVersion\s+"([^"]+)"', read_text(setup))
        if not m:
            problems.append("setup.iss 无 MyAppVersion")
        elif m.group(1) != v:
            problems.append(f"setup.iss 版本={m.group(1)} 与交付版本 {v} 不一致")
    elif at_least(v, "1.1.0"):
        problems.append("缺 desktop/setup.iss")
    verfile = cfg.repo / "backend" / "app" / "version.py"
    if verfile.is_file():
        m = re.search(r'APP_VERSION\s*=\s*"([^"]+)"', read_text(verfile))
        if m and m.group(1) != v:
            problems.append(f"backend/app/version.py={m.group(1)} 与交付版本不一致")
    elif at_least(v, "1.1.0"):
        problems.append("缺 backend/app/version.py（1.1.0 版本单一来源）")
    readme_text = read_text(a["readme"]) if a["readme"].is_file() else ""
    if v not in readme_text:
        problems.append("README 未写交付版本")
    rec.add("A02", "产物/README/源码版本号一致",
            "PASS" if not problems else ("PENDING" if not at_least(v, "1.1.0") else "FAIL"),
            "; ".join(problems) if problems else f"版本 {v} 一致", str(cfg.release / "README.md"))

    # A03 SHA256
    hashes = {}
    for key in ("installer", "zip"):
        p = Path(a[key])
        if p.is_file():
            hashes[key] = {"path": str(p), "size": p.stat().st_size, "sha256": sha256(p)}
    exe = a["green_dir"] / EXE_NAME
    if exe.is_file():
        hashes["green_exe"] = {"path": str(exe), "size": exe.stat().st_size,
                               "sha256": sha256(exe)}
    write_json(ev / "hashes.json", hashes)
    rec.add("A03", "产物 SHA256 记录", "PASS" if len(hashes) >= 3 else "FAIL",
            f"已记录 {len(hashes)} 项（证据 hashes.json）", str(ev / "hashes.json"))

    # A04 logs/data 残留（1.1.0 硬性；1.0.0 仅记录）
    residue = []
    if a["green_dir"].is_dir():
        for name in ("logs", "data"):
            if (a["green_dir"] / name).exists():
                residue.append(f"绿色目录含 {name}/")
    if a["green_dir"].is_dir() and (a["green_dir"] / "logs").is_dir():
        shutil.copytree(a["green_dir"] / "logs", ev / "green-logs-residue",
                        dirs_exist_ok=True)
    zip_res = []
    if a["zip"].is_file():
        with zipfile.ZipFile(a["zip"]) as z:
            names = z.namelist()
            top = {n.split("/")[0] for n in names if n}
            if len(top) != 1 or APP_NAME not in top:
                residue.append(f"zip 顶层目录异常: {sorted(top)}")
            for n in names:
                parts = n.split("/")
                if len(parts) >= 2 and parts[1] in ("logs", "data"):
                    zip_res.append(n)
            if zip_res:
                residue.append(f"zip 内含 logs/data {len(zip_res)} 项")
    status = "PASS" if not residue else ("PENDING" if not at_least(v, "1.1.0") else "FAIL")
    rec.add("A04", "绿色版无 logs/data 构建残留（zip 与目录）", status,
            "; ".join(residue) if residue else "无残留",
            str(ev / "green-logs-residue"))
    # zip 结构
    if a["zip"].is_file():
        with zipfile.ZipFile(a["zip"]) as z:
            names = z.namelist()
            top = sorted({n.split("/")[0] for n in names if n})
            bad = [n for n in names if n.startswith("/") or ".." in n.split("/")]
            required = [
                f"{APP_NAME}/{EXE_NAME}",
                f"{APP_NAME}/_internal/web/index.html",
                f"{APP_NAME}/_internal/python312.dll",
            ]
            if at_least(v, "1.1.0"):
                required += [f"{APP_NAME}/使用说明-先读我.txt",
                             f"{APP_NAME}/交付包目录说明.md"]
            missing_req = [n for n in required if n not in names]
            total = sum(i.file_size for i in z.infolist())
            info = {"entries": len(names), "top": top, "missing": missing_req,
                    "bad_paths": bad[:10], "uncompressed_mb": round(total / 1048576, 1)}
            write_json(ev / "zip-structure.json", info)
            ok = (top == [APP_NAME] and not missing_req and not bad and len(names) > 150)
            rec.add("A05", "zip 结构：单顶层目录 + exe/_internal/前端齐全",
                    "PASS" if ok else "FAIL",
                    f"条目={len(names)} 顶层={top} 缺={missing_req} 解压≈{info['uncompressed_mb']}MB",
                    str(ev / "zip-structure.json"))

    # A06 zip 内 exe 与绿色目录 exe 一致
    if a["zip"].is_file() and exe.is_file():
        with zipfile.ZipFile(a["zip"]) as z:
            member = f"{APP_NAME}/{EXE_NAME}"
            data = z.read(member) if member in z.namelist() else b""
        zh = hashlib.sha256(data).hexdigest()
        same = zh == sha256(exe)
        rec.add("A06", "zip 内主程序与绿色目录 exe 一致", "PASS" if same else "FAIL",
                f"zip_exe_sha={zh[:16]}… dir_exe_sha={sha256(exe)[:16]}…",
                str(ev / "hashes.json"))

    # A07 setup.iss 安装器行为静态核对（1.1.0 项分版本门控）
    if setup.is_file():
        text = read_text(setup)
        checks = {
            "AppId 固定": "AppId={{8A1C3B2D-4E5F-46A0-9B8C-7D6E5F4A3B2C}" in text,
            "按用户安装(lowest)": "PrivilegesRequired=lowest" in text,
            "默认装 LOCALAPPDATA": "{localappdata}\\Programs" in text,
            "覆盖升级保留目录": "UsePreviousAppDir=yes" in text,
            "安装前结束旧实例": "taskkill" in text,
            "开始菜单快捷方式": "{autoprograms}" in text,
            "Source 指向绿色目录": re.search(r"Source:\s*\".*release\\\\green", text) is not None
            or re.search(r"Source:\s*\"\.\.\\release\\green", text) is not None,
        }
        problems = [k for k, ok in checks.items() if not ok]
        detail = f"通过 {sum(checks.values())}/{len(checks)}"
        if at_least(v, "1.1.0"):
            task_line = re.search(r'Name:\s*"desktopicon"[^\r\n]*', text)
            run_lines = re.findall(r'^[ \t]*Filename:[^\r\n]*', text, re.M)
            extras = {
                "简体中文语言": "ChineseSimplified.isl" in text,
                "安装前必读(InfoBeforeFile)": "InfoBeforeFile" in text,
                "桌面快捷方式默认勾选": bool(task_line) and "unchecked" not in task_line.group(0),
                "卸载显示名": "UninstallDisplayName" in text,
                "AppComments": "AppComments" in text,
                "版本资源": "VersionInfoVersion" in text,
                "使用说明入口([Run])": any("使用说明-先读我.txt" in x for x in run_lines),
            }
            problems += [k for k, ok in extras.items() if not ok]
            detail += f"；1.1.0 项 {sum(extras.values())}/{len(extras)}"
        status = "PASS" if not problems else ("PENDING" if not at_least(v, "1.1.0") else "FAIL")
        rec.add("A07", "setup.iss 安装行为静态核对（按用户/覆盖升级/快捷方式）",
                status, detail + (f"；缺 {problems}" if problems else ""), str(setup))
        shutil.copy2(setup, ev / "setup.iss")

    # A08 安装包版本资源 + 1.1.0 向导/InfoBefore 素材（静态；不运行 GUI）
    if a["installer"].is_file():
        inst = a["installer"]
        ps = ("$v=(Get-Item -LiteralPath '" + str(inst).replace("'", "''")
              + "').VersionInfo; Write-Output ($v.FileVersion + '|' + $v.ProductVersion + '|' + "
                "$v.FileDescription + '|' + $v.CompanyName)")
        r = run_cmd(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], timeout=60)
        parts = (r["out"].strip().split("|") + ["", "", "", ""])[:4]
        info = {"FileVersion": parts[0].strip(), "ProductVersion": parts[1].strip(),
                "FileDescription": parts[2].strip(), "CompanyName": parts[3].strip(),
                "rc": r["rc"], "err": r["err"][:300]}
        ok = (r["rc"] == 0 and ver_tuple(info["FileVersion"]) == ver_tuple(v)
              and ver_tuple(info["ProductVersion"]) == ver_tuple(v))
        if at_least(v, "1.1.0"):
            info_before = cfg.repo / "desktop" / "安装前必读.txt"
            isl = cfg.repo / "desktop" / "Languages" / "ChineseSimplified.isl"
            info["infobefore_exists"] = info_before.is_file() and len(read_text(info_before)) > 100
            info["chinese_isl_exists"] = isl.is_file() and isl.stat().st_size > 5000
            ok = ok and info["infobefore_exists"] and info["chinese_isl_exists"]
        write_json(ev / "installer-version-info.json", info)
        rec.add("A08", "安装包版本资源 + 中文向导/安装前必读素材（静态）",
                "PASS" if ok else "FAIL",
                f"FileVersion={info['FileVersion']!r} ProductVersion={info['ProductVersion']!r} "
                f"说明={info['FileDescription']!r}"
                + (f" InfoBefore={info.get('infobefore_exists')} 中文语言={info.get('chinese_isl_exists')}"
                   if at_least(v, "1.1.0") else ""),
                str(ev / "installer-version-info.json"))
    return hashes


def green_group(cfg: Config, rec: Recorder, ev: Path, work: Path, log: Tee,
                env_info: dict) -> None:
    a = cfg.artifacts
    v = cfg.version
    green_ev = ev / "green"
    green_ev.mkdir(parents=True, exist_ok=True)

    # G01 解压 zip
    app_dir: Path | None = None
    if cfg.args.app_dir:
        app_dir = Path(cfg.args.app_dir).resolve()
        rec.add("G01", "解压绿色版 zip 到临时目录（或直接使用 --app-dir）",
                "PASS" if (app_dir / EXE_NAME).is_file() else "FAIL",
                f"--app-dir={app_dir}", str(app_dir))
    elif a["zip"].is_file():
        extract = work / "green-extract"
        if extract.exists():
            shutil.rmtree(extract, ignore_errors=True)
        t0 = time.time()
        try:
            with zipfile.ZipFile(a["zip"]) as z:
                names = z.namelist()
                z.extractall(extract)
            app_dir = extract / APP_NAME
            ok = (app_dir / EXE_NAME).is_file() and len(names) > 150
            rec.add("G01", "解压绿色版 zip 到临时目录", "PASS" if ok else "FAIL",
                    f"{len(names)} 条目 / {time.time() - t0:.1f}s → {app_dir}",
                    str(green_ev))
        except Exception as e:  # noqa: BLE001
            rec.add("G01", "解压绿色版 zip 到临时目录", "FAIL",
                    f"{type(e).__name__}: {e}", "")
    if not app_dir or not (app_dir / EXE_NAME).is_file():
        rec.add("G02", "绿色版 --diagnose 关键项", "BLOCKED", "绿色版目录不可用", "")
        return
    exe = app_dir / EXE_NAME

    # G02 diagnose
    d = diagnose(exe, cfg.port, green_ev / "diagnose.txt", log)
    ok2, detail2 = check_diagnose(d, v, "green/diagnose.txt")
    status = "PASS" if ok2 else ("PENDING" if not at_least(v, "1.1.0") and not d.get("版本") else "FAIL")
    rec.add("G02", "绿色版 --diagnose：打包态/前端/OCR/WebView2", status,
            detail2 + f"；WebView2={d.get('WebView2 Runtime')!r}",
            str(green_ev / "diagnose.txt"))
    # 1.1.0 版本行缺失单独给出 PENDING 说明
    if at_least(v, "1.1.0") and not d.get("版本"):
        rec.add("G02b", "diagnose 输出版本行（1.1.0 新增）", "PENDING",
                "1.1.0 需在 --diagnose 写 版本 行", str(green_ev / "diagnose.txt"))

    # G02c --version（1.1.0 新增；窗口程序输出会落 logs\app.log）
    if at_least(v, "1.1.0"):
        vlog = green_ev / "version-cmd.log"
        env = dict(os.environ)
        env.update({"OV_NO_DIALOG": "1", "OV_PORT": str(cfg.port + 1)})
        try:
            p = subprocess.Popen([str(exe), "--version"], env=env, cwd=str(app_dir),
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                out, err = p.communicate(timeout=30)
            except subprocess.TimeoutExpired:
                p.kill()
                out, err = p.communicate()
            text = (out or b"").decode("utf-8", "replace") + (err or b"").decode("utf-8", "replace")
            applog = app_dir / "logs" / "app.log"
            logtext = read_text(applog) if applog.is_file() else ""
            combined = text + "\n" + logtext
            vlog.write_text(combined, encoding="utf-8")
            ok = v in combined and p.returncode == 0
            rec.add("G02c", "exe --version 输出版本且退出码 0（1.1.0 新增）",
                    "PASS" if ok else "FAIL",
                    f"rc={p.returncode} stdout/stderr含版本={v in text} "
                    f"app.log含版本={v in logtext}", str(vlog))
        except Exception as e:  # noqa: BLE001
            rec.add("G02c", "exe --version 输出版本且退出码 0（1.1.0 新增）", "FAIL",
                    f"{type(e).__name__}: {e}", str(vlog))

    # G02d 绿色版根目录两份说明文档（1.1.0 新增）
    if at_least(v, "1.1.0"):
        for cid, filename, needs in (
            ("G02d", "使用说明-先读我.txt", ["_internal", "输出", "打不开"]),
            ("G02d2", "交付包目录说明.md", ["SHA256", "安装", "版本"]),
        ):
            doc = app_dir / filename
            text = read_text(doc)
            ok = doc.is_file() and len(text) > 800 and all(k in text for k in needs)
            if doc.is_file():
                shutil.copy2(doc, green_ev / filename)
            rec.add(cid, f"绿色版根目录含《{filename}》", "PASS" if ok else "FAIL",
                    f"exists={doc.is_file()} chars={len(text)} 关键词={needs}",
                    str(green_ev / filename))

    # G02e 缺 _internal / 缺前端资源的启动前检查
    documented = _bootloader_boundary_documented(cfg, app_dir)
    for cid, name, status, detail, evid in preflight_checks(app_dir, work, green_ev, "green"):
        if cid == "G02e1" and status == "FAIL" and documented:
            status = "PENDING"
            detail += ("；分发文档已明确该实际行为 → 按“已知边界（PyInstaller onedir 固有）”记录，"
                       "安装包/整目录分发不受影响")
        rec.add(cid, name, status, detail, evid)

    # 启动服务
    use_server_only = at_least(v, "1.1.0")
    holder = AppHolder(exe, cfg.port, work, log, use_server_only=use_server_only)
    log.write(f"[green] 启动打包版服务（{'--server-only' if use_server_only else '1.0.0 挂起主线程兼容模式'}）")
    started = holder.start()
    rec.add("G02f", f"绿色版启动本地服务（独立端口 {cfg.port}）",
            "PASS" if started else "FAIL",
            f"mode={holder.mode or 'failed'}")
    if at_least(v, "1.1.0"):
        pid = holder.proc.pid if holder.proc else 0
        titles = window_titles(pid) if pid else []
        rec.add("G02g", "1.1.0 新增 --server-only：无窗口阻塞式服务",
                "PASS" if holder.mode == "server-only" and not titles else "FAIL",
                f"实际 mode={holder.mode or 'failed'} 顶层窗口={titles}（期望 server-only 且无窗口）")
    if not started:
        rec.add("G03", "/api/system（版本/引擎信息）", "BLOCKED", "服务未启动", "")
        holder.stop(quiet=True)
        return
    shutil.copy2(app_dir / "logs" / "app.log", green_ev / "app.log") if (app_dir / "logs" / "app.log").is_file() else None
    try:
        functional_suite(holder, v, work, green_ev, rec, log)
        # 停止并确认端口关闭/无残留
        clean = holder.stop()
        time.sleep(0.5)
        rec.add("G13", "停止后端口关闭、无残留进程", "PASS" if clean else "FAIL",
                f"port_open={port_open(cfg.port)} clean={clean}", "")
    finally:
        holder.stop(quiet=True)


def installer_group(cfg: Config, rec: Recorder, ev: Path, work: Path, log: Tee,
                    env_info: dict) -> None:
    v = cfg.version
    a = cfg.artifacts
    # I01 安装器能力/现有安装记录
    ok_env = env_info.get("registry_write") is True and env_info.get("startmenu_write") is True
    existing = env_info.get("existing_install")
    rec.add("I01", "安装器执行环境探测（HKCU/开始菜单可写 + 现有安装记录）",
            "PASS",
            f"完整性={env_info.get('integrity')} registry_write={env_info.get('registry_write')} "
            f"startmenu_write={env_info.get('startmenu_write')} "
            f"现有安装={'有' if existing else '无'}",
            str(ev / "env-install-capability.json"))

    if cfg.skip_installer:
        rec.add("I02", "安装/升级/卸载执行", "SKIP", "--skip-installer", "")
        return
    if not cfg.allow_install:
        reason = ("未指定 --allow-system-install：安装器需要写 HKCU 卸载项与开始菜单，"
                  "本脚本默认只做静态核对，避免污染真实安装。")
        for cid, name in (
            ("I02", "静默安装到独立目录"),
            ("I03", "快捷方式 + 卸载注册项"),
            ("I04", "安装版 --diagnose"),
            ("I05", "安装版服务接口"),
            ("I06", "1.0.0→1.1.0 覆盖升级保留 data\\config.json"),
            ("I07", "升级后快捷方式/注册项"),
            ("I08", "安装版 1.1.0 服务接口"),
            ("I09", "静默卸载清理"),
        ):
            rec.add(cid, name, "BLOCKED", reason, "")
        return
    if not ok_env:
        rec.add("I02", "安装/升级/卸载执行", "BLOCKED",
                f"当前会话仍不能写 HKCU/开始菜单（完整性={env_info.get('integrity')}），"
                "请用 danger-full-access 或普通（非低完整性）会话运行。",
                str(ev / "env-install-capability.json"))
        return
    run_installer_suite(cfg, rec, ev, work, log, v, a, env_info)


def finalize_cleanup(cfg: Config, rec: Recorder, log: Tee,
                     holder: AppHolder | None = None) -> None:
    if holder is not None:
        holder.stop(quiet=True)
    # 删除临时解压/安装/输出（保留证据目录）
    for name in ("green-extract", "install", "stage", "exe-only", "exe-only-green",
                 "exe-no-web-green"):
        p = cfg.work / name
        if p.exists() and not cfg.keep:
            shutil.rmtree(p, ignore_errors=True)
    leftover = []
    if port_open(cfg.port):
        leftover.append(f"端口 {cfg.port} 仍被监听")
    proc = run_cmd(["powershell", "-NoProfile", "-Command",
                    "Get-Process | Where-Object { $_.Path -like '*\\.tmp\\delivery\\*' } | "
                    "Select-Object -ExpandProperty Id"], timeout=30)
    pids = [x for x in proc["out"].split() if x.strip().isdigit()]
    if pids:
        leftover.append(f"仍有本工具的残留进程 pid={pids}")
    rec.add("Z02", "结束清理：临时目录/进程/端口", "PASS" if not leftover else "FAIL",
            "; ".join(leftover) if leftover else
            "临时解压/安装目录已删除，无残留进程，端口已释放",
            str(cfg.work))


def real_env_group(cfg: Config, rec: Recorder, env_info: dict, ev: Path) -> None:
    """确认真实 %LOCALAPPDATA% 安装未被污染。"""
    problems = []
    if env_info.get("existing_install"):
        d = Path(env_info["existing_install"]["dir"])
        exe = d / EXE_NAME
        if not exe.is_file():
            problems.append("真实安装的主程序不见了")
        elif env_info["existing_install"].get("exe_sha256") != sha256(exe):
            problems.append("真实安装主程序 SHA256 变了")
    if env_info.get("existing_reg") and winreg:
        loc = reg_query("InstallLocation")
        expect = env_info["existing_reg"].get("InstallLocation") or ""
        if loc and expect and loc.rstrip("\\").lower() != expect.rstrip("\\").lower():
            problems.append(f"真实卸载注册项 InstallLocation 变为 {loc!r}")
    rec.add("Z01", "真实 %LOCALAPPDATA% 安装未被污染", "PASS" if not problems else "FAIL",
            "; ".join(problems) if problems else
            ("已安装 1.0.0 未受影响" if env_info.get("existing_install") else "本机无真实安装"),
            str(ev / "env-install-capability.json"))


def write_summary(cfg: Config, rec: Recorder, ev: Path, env: dict,
                  hashes: dict) -> None:
    counts = rec.statuses()
    lines = [
        "# OV 双层 PDF 转换器 · 交付验收执行摘要",
        "",
        f"- 执行时间：{datetime.now().isoformat(timespec='seconds')}",
        f"- 被测版本：**{cfg.version}**",
        f"- 运行环境：{env.get('os')} / {env.get('arch')} / Python {env.get('python')} / "
        f"会话完整性 {env.get('integrity')}",
        f"- 端口：{cfg.port}；证据目录：`{ev}`",
        f"- 结果：PASS {counts['PASS']} · FAIL {counts['FAIL']} · "
        f"PENDING {counts['PENDING']} · BLOCKED {counts['BLOCKED']} · SKIP {counts['SKIP']}",
        "",
        "## 产物 SHA256",
        "",
        "| 产物 | 大小 | SHA256 |",
        "|---|---|---|",
    ]
    for key, item in hashes.items():
        lines.append(f"| {key} | {item['size']} | `{item['sha256']}` |")
    lines += ["", "## 用例结果", "", "| ID | 用例 | 结果 | 说明 | 证据 |", "|---|---|---|---|---|"]
    for c in rec.cases:
        detail = (c["detail"] or "").replace("|", "\\|").replace("\n", " ")
        evid = c["evidence"].replace("|", "\\|")
        lines.append(f"| {c['id']} | {c['name']} | **{c['status']}** | {detail[:220]} | {evid} |")
    fails = [c for c in rec.cases if c["status"] == "FAIL"]
    lines += ["", "## FAIL 明细", ""]
    if fails:
        for c in fails:
            lines.append(f"- **{c['id']} {c['name']}**：{c['detail']}（证据：{c['evidence']}）")
    else:
        lines.append("无。")
    write_json(ev / "results.json", {
        "version": cfg.version,
        "started": rec.t0,
        "environment": env,
        "hashes": hashes,
        "cases": rec.cases,
        "counts": counts,
    })
    (ev / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description="OV 双层 PDF 转换器交付包独立验收")
    ap.add_argument("--release-dir", default="", help="release 目录（默认 <repo>/release）")
    ap.add_argument("--workdir", default="", help="证据/临时目录（默认 <repo>/.tmp/delivery/<时间戳>）")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT, help="独立端口（默认 8123）")
    ap.add_argument("--expect-version", default="", help="期望交付版本（默认从 release/README.md 推断）")
    ap.add_argument("--app-dir", default="", help="直接验收某个已解压/已安装目录（跳过 zip 解压）")
    ap.add_argument("--installer", default="", help="覆盖安装包路径（默认按版本在 release/installer 查找）")
    ap.add_argument("--zip", default="", help="覆盖绿色版 zip 路径")
    ap.add_argument("--green-dir", default="", help="覆盖绿色版目录路径（与 zip 内主程序比对）")
    ap.add_argument("--allow-system-install", action="store_true",
                    help="允许执行真实安装/升级/卸载（需可写 HKCU/开始菜单；执行前自动备份、结束还原）")
    ap.add_argument("--skip-installer", action="store_true", help="完全跳过安装器用例")
    ap.add_argument("--keep", action="store_true", help="保留临时解压/安装目录（排障用）")
    ap.add_argument("--only", default="",
                    help="只跑指定分组，逗号分隔：artifacts,green,installer,cleanup（默认全部）")
    args = ap.parse_args()

    cfg = Config(args)
    cfg.version = detect_version(cfg)
    cfg.artifacts = collect_artifacts(cfg)
    cfg.work.mkdir(parents=True, exist_ok=True)
    cfg.evidence = cfg.work
    tee = Tee(cfg.work / "console.log")
    rec = Recorder(tee)
    env = {
        "os": f"{os.name} {sys.getwindowsversion().major if hasattr(sys, 'getwindowsversion') else ''}",
        "arch": os.environ.get("PROCESSOR_ARCHITECTURE", ""),
        "python": sys.version.split()[0],
        "integrity": "",
    }
    log = tee
    log.write(f"=== OV 交付验收 {datetime.now().isoformat(timespec='seconds')} ===")
    log.write(f"repo={cfg.repo}")
    log.write(f"release={cfg.release}")
    log.write(f"version={cfg.version} port={cfg.port}")
    log.write(f"work={cfg.work}")
    log.write(f"allow_system_install={cfg.allow_install} skip_installer={cfg.skip_installer}")
    log.write("")

    holder = None
    try:
        if os.name != "nt":
            log.write("本工具仅支持 Windows。")
            return 2
        env_info = probe_system_install_capability(cfg.evidence)
        env["integrity"] = env_info.get("integrity", "")
        nproc = os.cpu_count()
        log.write(f"环境：完整性={env['integrity']} CPU={nproc} "
                  f"已有安装={env_info.get('existing_install')}")
        log.write("")

        groups = ({g.strip() for g in args.only.split(",") if g.strip()}
                  if args.only else {"artifacts", "green", "installer", "cleanup"})
        hashes: dict = {}
        if "artifacts" in groups:
            hashes = artifacts_group(cfg, rec, cfg.evidence, log)
        if "green" in groups:
            green_group(cfg, rec, cfg.evidence, cfg.work, log, env_info)
        if "installer" in groups:
            installer_group(cfg, rec, cfg.evidence, cfg.work, log, env_info)
        if "cleanup" in groups or True:
            real_env_group(cfg, rec, env_info, cfg.evidence)
            finalize_cleanup(cfg, rec, log, holder)
        write_summary(cfg, rec, cfg.evidence, env, hashes)
    except Exception as e:  # noqa: BLE001
        log.write("\n[FATAL] " + "".join(traceback.format_exception(e)))
        try:
            write_summary(cfg, rec, cfg.evidence, env, {})
        except Exception:
            pass
        return 2
    finally:
        tee.close()

    counts = rec.statuses()
    print("\n" + "=" * 78)
    print(f"结果：PASS {counts['PASS']} · FAIL {counts['FAIL']} · PENDING {counts['PENDING']} "
          f"· BLOCKED {counts['BLOCKED']} · SKIP {counts['SKIP']}")
    print(f"证据：{cfg.evidence}")
    print(f"摘要：{cfg.evidence / 'summary.md'}")
    fails = [c for c in rec.cases if c["status"] == "FAIL"]
    if fails:
        print("\nFAIL：")
        for c in fails:
            print(f"  - {c['id']} {c['name']}: {c['detail'][:200]}")
    return rec.exit_code()


if __name__ == "__main__":
    sys.exit(main())
