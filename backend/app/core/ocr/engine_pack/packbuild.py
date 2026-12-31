"""引擎包「运行库装配」公共逻辑：从 wheel / site-packages 搬 runtime，并刷新 manifest 哈希。

CLI（``scripts/build_runtime_pack.py``）和下载器（``download.py``）共用这一份，
避免「手动搬一次、自动下载搬一次」两份实现漂移。
"""
from __future__ import annotations

import json
import shutil
import time
import zipfile
from pathlib import Path

from .manifest import make_manifest_files

_SKIP_SUFFIX = (".pyc", ".pdb", ".lib", ".exp", ".ixx")


def _keep(name: str) -> bool:
    if "__pycache__" in name:
        return False
    return not name.endswith(_SKIP_SUFFIX)


def copy_ort_from_site_packages(sp: Path, dest: Path) -> list[str]:
    """把 ``<site-packages>/onnxruntime`` 整个搬进 ``dest/onnxruntime``（含 DirectML.dll 提升）。"""
    src = Path(sp) / "onnxruntime"
    if not src.is_dir():
        raise FileNotFoundError(f"{sp} 下没有 onnxruntime/")
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        src,
        dest / "onnxruntime",
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pdb", "*.lib", "*.exp"),
    )
    moved = ["onnxruntime"]
    for candidate in (Path(sp) / "DirectML.dll", src / "capi" / "DirectML.dll"):
        if candidate.is_file() and not (dest / "DirectML.dll").exists():
            shutil.copy2(candidate, dest / "DirectML.dll")
            moved.append("DirectML.dll")
            break
    return moved


def extract_from_wheel(whl: Path, dest: Path) -> list[str]:
    """从 .whl 里只抽 ``onnxruntime/**``（wheel 里的 .data 脚本等一律不要）。"""
    dest.mkdir(parents=True, exist_ok=True)
    moved: list[str] = []
    with zipfile.ZipFile(whl) as zf:
        root = dest.resolve()
        planned = []
        for info in zf.infolist():
            name = info.filename
            if info.is_dir() or not name.startswith("onnxruntime/") or not _keep(name):
                continue
            parts = name.split("/")
            if any(not part or part.endswith((".", " ")) or "\\" in part or ":" in part for part in parts):
                raise ValueError("\u5F15\u64CE\u5305\u8DEF\u5F84\u65E0\u6548\uFF0C\u8BF7\u91CD\u65B0\u4E0B\u8F7D\u5B98\u65B9\u8FD0\u884C\u5E93\u3002")
            target = root.joinpath(*parts)
            if not target.resolve().is_relative_to(root):
                raise ValueError("\u5F15\u64CE\u5305\u8DEF\u5F84\u8D85\u51FA\u5B89\u88C5\u76EE\u5F55\uFF0C\u5DF2\u505C\u6B62\u5B89\u88C5\u3002")
            planned.append((info, target))
        for info, target in planned:
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as fh, open(target, "wb") as out:
                shutil.copyfileobj(fh, out)
            moved.append(info.filename)
    capi = dest / "onnxruntime" / "capi" / "DirectML.dll"
    if capi.is_file():  # 提到顶层，便于 manifest 的 dll_dirs 直接命中
        dll = dest / "DirectML.dll"
        if not dll.resolve().is_relative_to(root) or not capi.resolve().is_relative_to(root):
            raise ValueError("运行库路径超出安装目录，已停止安装。")
        shutil.copy2(capi, dll)
        moved.append("DirectML.dll")
    return moved


def rewrite_manifest(pack_dir: Path, extra_note: str = "") -> dict:
    """重算 ``files[]``（sha256+size），并给 version 打当天时间戳。"""
    mf = pack_dir / "manifest.json"
    raw = json.loads(mf.read_text(encoding="utf-8"))
    raw["files"] = make_manifest_files(pack_dir, patterns=("runtime/**/*",))
    stamp = time.strftime("%Y.%m.%d")
    if not str(raw.get("version") or "").endswith(stamp):
        base = str(raw.get("version") or "0").split("-")[0]
        raw["version"] = f"{base}-{stamp}"
    if extra_note:
        raw["notes"] = (raw.get("notes", "") + " " + extra_note).strip()
    mf.write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return raw


def swap_runtime(pack_dir: Path, staged: Path) -> Path | None:
    """把 ``staged``（新的 runtime 目录）换上去，旧目录留成 ``runtime.bak`` 供回滚。

    返回旧目录路径（没有旧目录则 None）。
    """
    runtime = pack_dir / "runtime"
    backup = pack_dir / "runtime.bak"
    if backup.exists():
        shutil.rmtree(backup, ignore_errors=True)
    if runtime.exists():
        runtime.rename(backup)
        old: Path | None = backup
    else:
        old = None
    staged.rename(runtime)
    return old


def rollback(pack_dir: Path) -> bool:
    """回滚到 ``runtime.bak``。"""
    runtime = pack_dir / "runtime"
    backup = pack_dir / "runtime.bak"
    if not backup.exists():
        return False
    shutil.rmtree(runtime, ignore_errors=True)
    backup.rename(runtime)
    return True
