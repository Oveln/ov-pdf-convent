"""引擎包登记表：扫描 → 过滤兼容 → 评分 → 选中。

搜索路径（按优先级）：
1. ``OV_RUNTIME_DIR`` 环境变量（用户/运维指定的额外目录）
2. ``settings.DATA_DIR/runtimes``（用户下载安装的包，可增删，升级不覆盖）
3. ``settings.ROOT/runtimes``（随安装包分发的内置包，冻结后在 ``_MEIPASS`` 下）
"""
from __future__ import annotations

import os
from pathlib import Path

from .... import settings
from .manifest import MANIFEST_NAME, ManifestError, PackManifest, load_manifest
from .probe import Facts
from .devices import compatible_devices

BUILTIN_ID = "builtin-cpu"


def search_dirs() -> list[Path]:
    """按优先级返回候选目录（实时读环境变量，便于测试与运维热切换）。"""
    dirs: list[Path] = []
    extra = os.environ.get("OV_RUNTIME_DIR")
    if extra:
        dirs.append(Path(extra))
    dirs.append(settings.RUNTIME_DIR)  # 默认 = DATA_DIR/runtimes
    dirs.append(settings.ROOT / "runtimes")  # 随安装包分发（冻结后在 _MEIPASS 下）
    out: list[Path] = []
    for d in dirs:
        try:
            if d.is_dir() and d.resolve() not in {p.resolve() for p in out}:
                out.append(d)
        except OSError:
            continue
    return out


def discover(dirs: list[Path] | None = None) -> tuple[list[PackManifest], list[str]]:
    """返回 ``(可用清单, 加载失败原因)``；坏包只记录不抛。"""
    packs: list[PackManifest] = []
    errors: list[str] = []
    seen: set[str] = set()
    for base in dirs if dirs is not None else search_dirs():
        for child in sorted(base.iterdir() if base.is_dir() else []):
            if not child.is_dir() or not (child / MANIFEST_NAME).is_file():
                continue
            try:
                m = load_manifest(child)
            except ManifestError as exc:
                errors.append(str(exc))
                continue
            if m.id in seen:  # 先扫到的目录优先（用户包 > 内置包）
                continue
            seen.add(m.id)
            packs.append(m)
    return packs, errors


def explain(packs: list[PackManifest], facts: Facts) -> list[dict]:
    rows = []
    for p in packs:
        reason = p.reject_reason(facts)
        rows.append({
            "id": p.id,
            "name": p.name,
            "version": p.version,
            "provider": p.provider,
            "compatible_devices": [g.id for g in compatible_devices(p, facts)],
            "isolation": p.isolation,
            "rank": p.rank,
            "score": 0 if reason else p.score(facts),
            "usable": not reason,
            "reason": reason,
            "notes": p.notes,
            "root": str(p.root),
        })
    rows.sort(key=lambda r: (not r["usable"], -r["score"], r["id"]))
    return rows


class UnknownEngine(LookupError):
    pass


def resolve(
    wanted: str,
    packs: list[PackManifest],
    facts: Facts,
) -> tuple[PackManifest, str]:
    """按设置挑包。``wanted``：``auto`` / 包 id / 旧参数 ``cpu``、``dml``。"""
    wanted = (wanted or "auto").strip().lower()
    aliases = {"cpu": BUILTIN_ID, "dml": "win-x64-amd-dml", "gpu": "auto"}

    if wanted not in ("", "auto"):
        target = aliases.get(wanted, wanted)
        for p in packs:
            if p.id == target:
                reason = p.reject_reason(facts)
                if reason:
                    raise UnknownEngine(
                        f"引擎包 {p.id} 不可用：{reason}；本次没有切换引擎。"
                        f"请按上面的原因处理后重新选择引擎。"
                    )
                return p, f"显式指定 {p.id}"
        raise UnknownEngine(
            f"找不到引擎包 {target}；现有：{', '.join(sorted(p.id for p in packs)) or '无'}；"
            f"本次没有切换引擎。请在引擎页重新选择引擎包。"
        )

    usable = [p for p in packs if not p.reject_reason(facts)]
    if not usable:
        raise UnknownEngine(
            "没有可用引擎包：本次没有切换引擎。请先在引擎页安装引擎包（至少保留内置 CPU 引擎）。"
        )
    usable.sort(key=lambda p: (-p.score(facts), p.id))
    best = usable[0]
    return best, f"自动选择（rank={best.rank} score={best.score(facts)}）"
