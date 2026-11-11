r"""命令行安装引擎包（国内镜像优先，失败自动换源）。

用法::

    # 装 DirectML 包（自动选清华/中科大/阿里云…镜像里最新的 onnxruntime-directml）
    python scripts/install_engine_pack.py --id win-x64-amd-dml

    # 指定镜像 / 版本 / 本地 wheel（离线机器用）
    python scripts/install_engine_pack.py --id win-x64-amd-dml --mirror ustc
    python scripts/install_engine_pack.py --id win-x64-amd-dml --version 1.22.0
    python scripts/install_engine_pack.py --id win-x64-amd-dml --whl D:\tmp\onnxruntime_directml-*.whl

    # 只探镜像能不能通
    python scripts/install_engine_pack.py --list-mirrors
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from app.core.ocr.engine_pack import download  # noqa: E402
from app.core.ocr.engine_pack.installer import target_dir  # noqa: E402


def _progress(stage: str, pct: float, msg: str) -> None:
    bar = ""
    if stage == "download":
        filled = int(pct // 4)
        bar = "[" + "#" * filled + "." * (25 - filled) + f"] {pct:5.1f}%  "
    print(f"\r{stage:8s} {bar}{msg[:80]:<80}", end="", flush=True)
    if stage in ("done", "extract"):
        print()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="下载并安装引擎包运行库")
    ap.add_argument("--id", help="引擎包 id（runtimes/<id>）")
    ap.add_argument("--package", default=None, help="PyPI 包名，默认取 manifest.download.package")
    ap.add_argument("--version", default=None, help="指定版本，默认最新")
    ap.add_argument("--mirror", default=None, help="只用某个镜像：tuna/ustc/aliyun/tencent/huawei/pypi")
    ap.add_argument("--whl", default=None, help="本地 wheel（离线安装）")
    ap.add_argument("--list-mirrors", action="store_true", help="探测各镜像可用性后退出")
    args = ap.parse_args(argv)

    if args.list_mirrors:
        rows = download.probe_mirrors()
        print(f"{'镜像':<10} {'可用':<6} {'最新版本':<12} 文件/原因")
        for r in rows:
            ok = "yes" if r.get("ok") else "no"
            print(f"{r['mirror']:<10} {ok:<6} {r.get('version', '-'):<12} "
                  f"{r.get('file', r.get('error', ''))}")
        return 0 if any(r.get("ok") for r in rows) else 1

    if not args.id:
        ap.error("--id 必填（或使用 --list-mirrors）")

    pack_dir = target_dir(args.id)
    print(f"引擎包目录：{pack_dir}")
    info = download.install(
        pack_dir,
        package=args.package or "onnxruntime-directml",
        version=args.version,
        mirrors=(args.mirror,) if args.mirror else None,
        whl=Path(args.whl) if args.whl else None,
        on_progress=_progress,
    )
    print(f"\n[ok] {args.id} 安装完成：{info['files']} 个文件 / "
          f"{info['bytes'] / 1048576:.1f} MiB（来源 {info['mirror']} {info['version']}）")
    print("下一步：python scripts/bench_engine_pack.py --engines builtin-cpu," + args.id)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
