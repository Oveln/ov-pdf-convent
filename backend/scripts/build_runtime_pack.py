"""把一个 onnxruntime 构建搬成引擎包（相当于 LM Studio 的「下载运行时」）。

用法
----
从**已安装**的环境搬::

    python scripts/build_runtime_pack.py --id win-x64-amd-dml ^
        --site-packages D:\\tmp\\dml-venv\\Lib\\site-packages

从 wheel 直接搬（不装、不污染当前环境）::

    pip download onnxruntime-directml --only-binary :all: -d D:\\tmp\\whl
    python scripts/build_runtime_pack.py --id win-x64-amd-dml ^
        --wheel D:\\tmp\\whl\\onnxruntime_directml-*-cp312-cp312-win_amd64.whl

产物：``backend/runtimes/<id>/runtime/onnxruntime/...``（+ ``DirectML.dll``），
并重写该包 manifest 的 ``files``（sha256 + size），宿主据此校验完整性。
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
import zipfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from app.core.ocr.engine_pack.manifest import load_manifest, make_manifest_files  # noqa: E402

RUNTIMES = BACKEND / "runtimes"
# 包里不需要搬的东西（体积/安全性）
_SKIP_NAMES = {".pyc", ".pdb", ".lib", ".exp", ".ixx", "lib", "Lib", "unittest"}


def copy_ort_from_site_packages(sp: Path, dest: Path) -> list[str]:
    src = sp / "onnxruntime"
    if not src.is_dir():
        raise SystemExit(f"{sp} 下没有 onnxruntime/")
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        src,
        dest / "onnxruntime",
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pdb", "*.lib", "*.exp"),
    )
    moved = ["onnxruntime"]
    # DirectML.dll 有的版本放在 onnxruntime/capi/，也有放在 site-packages 根的
    for candidate in (sp / "DirectML.dll", src / "capi" / "DirectML.dll"):
        if candidate.is_file() and not (dest / "DirectML.dll").exists():
            shutil.copy2(candidate, dest / "DirectML.dll")
            moved.append("DirectML.dll")
            break
    return moved


def extract_from_wheel(whl: Path, dest: Path) -> list[str]:
    dest.mkdir(parents=True, exist_ok=True)
    moved: list[str] = []
    with zipfile.ZipFile(whl) as zf:
        for info in zf.infolist():
            name = info.filename
            if not name.startswith("onnxruntime/"):
                continue
            if "__pycache__" in name or name.endswith((".pyc", ".pdb", ".lib", ".exp")):
                continue
            if info.is_dir():
                continue
            target = dest / name
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as fh, open(target, "wb") as out:
                shutil.copyfileobj(fh, out)
            moved.append(name)
    capi = dest / "onnxruntime" / "capi" / "DirectML.dll"
    if capi.is_file():  # 提到顶层，方便 dll_dirs 直接命中
        shutil.copy2(capi, dest / "DirectML.dll")
        moved.append("DirectML.dll")
    return moved


def rewrite_manifest(pack_dir: Path, extra_note: str = "") -> dict:
    mf = pack_dir / "manifest.json"
    raw = json.loads(mf.read_text(encoding="utf-8"))
    raw["files"] = make_manifest_files(pack_dir, patterns=("runtime/**/*",))
    stamp = time.strftime("%Y.%m.%d")
    if not str(raw.get("version") or "").endswith(stamp):
        raw["version"] = f"{raw.get('version', '0').split('-')[0]}-{stamp}"
    if extra_note:
        raw["notes"] = (raw.get("notes", "") + " " + extra_note).strip()
    mf.write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return raw


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="生成引擎包的 runtime/ 并刷新 manifest 哈希")
    ap.add_argument("--id", required=True, help="引擎包 id（runtimes/<id>）")
    ap.add_argument("--site-packages", help="装有 onnxruntime 的 site-packages 目录")
    ap.add_argument("--wheel", help="onnxruntime 的 .whl 文件")
    ap.add_argument("--force", action="store_true", help="清空已有 runtime/ 再搬")
    args = ap.parse_args(argv)

    if bool(args.site_packages) == bool(args.wheel):
        raise SystemExit("--site-packages 与 --wheel 必须二选一")

    pack_dir = RUNTIMES / args.id
    if not (pack_dir / "manifest.json").is_file():
        raise SystemExit(f"没有引擎包 {pack_dir}（先建目录和 manifest.json）")
    load_manifest(pack_dir)  # 先校验清单本身合法

    runtime = pack_dir / "runtime"
    if runtime.exists() and args.force:
        shutil.rmtree(runtime)
    runtime.mkdir(parents=True, exist_ok=True)

    if args.site_packages:
        moved = copy_ort_from_site_packages(Path(args.site_packages), runtime)
    else:
        moved = extract_from_wheel(Path(args.wheel), runtime)

    raw = rewrite_manifest(pack_dir, extra_note=f"runtime 更新于 {time.strftime('%Y-%m-%d')}")
    total = sum(f["size"] for f in raw["files"])
    print(f"[ok] {args.id}: 搬入 {len(moved)} 项，runtime/ 共 "
          f"{len(raw['files'])} 个文件 / {total / (1024 * 1024):.1f} MiB")
    for f in raw["files"][:6]:
        print(f"     {f['path']}  {f['size'] / 1024:.0f} KiB  {f['sha256'][:12]}…")
    if len(raw["files"]) > 6:
        print(f"     … 另 {len(raw['files']) - 6} 个")
    print("验证：python scripts/bench_engine_pack.py --engines builtin-cpu," + args.id)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
