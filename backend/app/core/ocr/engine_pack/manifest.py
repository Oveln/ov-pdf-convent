"""引擎包清单：``manifest.json`` 的解析、兼容性判定与文件校验。

清单是宿主与包之间**唯一**的契约。新增一个硬件后端 = 新增一个目录 + 一份清单，
宿主代码零改动。字段说明见 ``docs/设计/可插拔引擎-设计.md``。
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MANIFEST_NAME = "manifest.json"
SCHEMA = 1
HOST_API = 1  # 宿主与 adapter 的接口版本，不兼容直接判为不可用

_ANY = {"any", "*"}


class ManifestError(ValueError):
    """清单非法 / 与宿主不兼容 / 文件哈希不符。"""


@dataclass
class FileSpec:
    path: str
    sha256: str = ""
    size: int = 0


@dataclass
class PackManifest:
    root: Path
    id: str
    name: str
    version: str
    provider: str
    rank: int
    isolation: str
    entry: str
    targets: dict[str, Any] = field(default_factory=dict)
    runtime: dict[str, Any] = field(default_factory=dict)
    files: list[FileSpec] = field(default_factory=list)
    download: dict[str, Any] = field(default_factory=dict)
    params: dict[str, Any] = field(default_factory=dict)
    notes: str = ""
    schema: int = SCHEMA
    host_api: int = HOST_API

    # ---------------- 便捷访问 ----------------
    @property
    def os_list(self) -> set[str]:
        return {str(x).lower() for x in self.targets.get("os") or ["any"]}

    @property
    def arch_list(self) -> set[str]:
        return {str(x).lower() for x in self.targets.get("arch") or ["any"]}

    @property
    def vendor_list(self) -> set[str]:
        return {str(x).lower() for x in self.targets.get("vendor") or ["any"]}

    @property
    def min_mem_mb(self) -> int:
        return int(self.targets.get("min_mem_mb") or 0)

    @property
    def python_path(self) -> list[str]:
        return [str(p) for p in self.runtime.get("python_path") or []]

    @property
    def dll_dirs(self) -> list[str]:
        return [str(p) for p in self.runtime.get("dll_dirs") or []]

    @property
    def runtime_env(self) -> dict[str, str]:
        return {str(k): str(v) for k, v in (self.runtime.get("env") or {}).items()}

    @property
    def entry_file(self) -> Path:
        module, _, func = self.entry.partition(":")
        return self.root / module.strip()

    @property
    def entry_func(self) -> str:
        _, _, func = self.entry.partition(":")
        return func.strip() or "create"

    # ---------------- 兼容性 ----------------
    def reject_reason(self, facts) -> str:
        """返回不可用原因；可用返回空串。"""
        if self.schema != SCHEMA:
            return f"清单 schema={self.schema}，宿主支持 {SCHEMA}"
        if self.host_api != HOST_API:
            return f"host_api={self.host_api}，宿主接口版本 {HOST_API}"
        if _ANY.isdisjoint(self.os_list) and facts.os_name not in self.os_list:
            return f"仅支持 {sorted(self.os_list)}，当前 {facts.os_name}"
        if _ANY.isdisjoint(self.arch_list) and facts.arch not in self.arch_list:
            return f"仅支持 {sorted(self.arch_list)}，当前 {facts.arch}"
        if not self.entry_file.is_file():
            return f"入口缺失：{self.entry_file.name}"
        # 运行时是否已装：目录/文件层面先过一遍（哈希校验放在 verify()）
        for d in self.python_path + self.dll_dirs:
            if not (self.root / d).is_dir():
                return f"运行时未安装：{d}/ 缺失（用 scripts/build_runtime_pack.py 生成）"
        for spec in self.files:
            p = self.root / spec.path
            if not p.is_file():
                return f"缺少运行库文件 {spec.path}"
            if spec.size and p.stat().st_size != spec.size:
                return f"{spec.path} 大小不符（可能下载不完整）"
        vendors = self.vendor_list
        if _ANY.isdisjoint(vendors):
            have = facts.gpu_vendors
            if not have:
                return "需要 GPU，未探测到"
            if not (vendors & have):
                return f"需要 {sorted(vendors)}，探测到 {sorted(have)}"
            gpu = facts.best_gpu_for(vendors)
            if self.min_mem_mb and gpu is not None and gpu.mem_mb and gpu.mem_mb < self.min_mem_mb:
                return f"显存 {gpu.mem_mb}MB < 要求 {self.min_mem_mb}MB"
        return ""

    def score(self, facts) -> int:
        """同平台多个包都可用时的优先级：rank 为主，精确匹配加成分。"""
        s = self.rank
        vendors = self.vendor_list
        if _ANY.isdisjoint(vendors) and vendors & facts.gpu_vendors:
            s += 20
        if _ANY.isdisjoint(self.os_list) and facts.os_name in self.os_list:
            s += 3
        if _ANY.isdisjoint(self.arch_list) and facts.arch in self.arch_list:
            s += 2
        return s

    # ---------------- 文件校验 ----------------
    def verify(self, check_hash: bool = True) -> None:
        for spec in self.files:
            p = self.root / spec.path
            if not p.is_file():
                raise ManifestError(f"{self.id}: 缺少文件 {spec.path}")
            if spec.size and p.stat().st_size != spec.size:
                raise ManifestError(
                    f"{self.id}: {spec.path} 大小不符（{p.stat().st_size} != {spec.size}）"
                )
            if check_hash and spec.sha256:
                got = sha256_file(p)
                if got != spec.sha256.lower():
                    raise ManifestError(f"{self.id}: {spec.path} 哈希不符")


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while block := fh.read(chunk):
            h.update(block)
    return h.hexdigest()


def load_manifest(root: Path) -> PackManifest:
    f = Path(root) / MANIFEST_NAME
    if not f.is_file():
        raise ManifestError(f"{root} 下没有 {MANIFEST_NAME}")
    try:
        raw = json.loads(f.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise ManifestError(f"{f} 不是合法 JSON：{exc}") from exc

    for key in ("id", "entry"):
        if not str(raw.get(key) or "").strip():
            raise ManifestError(f"{f} 缺少必填字段 {key}")

    return PackManifest(
        root=Path(root).resolve(),
        id=str(raw["id"]),
        name=str(raw.get("name") or raw["id"]),
        version=str(raw.get("version") or "0"),
        provider=str(raw.get("provider") or "custom"),
        rank=int(raw.get("rank") or 0),
        isolation=str(raw.get("isolation") or "inline").lower(),
        entry=str(raw["entry"]),
        targets=dict(raw.get("targets") or {}),
        runtime=dict(raw.get("runtime") or {}),
        files=[
            FileSpec(
                path=str(x["path"]),
                sha256=str(x.get("sha256") or ""),
                size=int(x.get("size") or 0),
            )
            for x in raw.get("files") or []
        ],
        download=dict(raw.get("download") or {}),
        params=dict(raw.get("params") or {}),
        notes=str(raw.get("notes") or ""),
        schema=int(raw.get("schema") or SCHEMA),
        host_api=int(raw.get("host_api") or HOST_API),
    )


def make_manifest_files(root: Path, patterns: tuple[str, ...] = ("**/*",)) -> list[dict]:
    """打包脚本用：为 ``root`` 下匹配到的运行库生成 files 列表。"""
    root = Path(root)
    seen: dict[str, dict] = {}
    for pat in patterns:
        for p in root.glob(pat):
            if not p.is_file():
                continue
            rel = p.relative_to(root).as_posix()
            if rel in seen:
                continue
            seen[rel] = {
                "path": rel,
                "sha256": sha256_file(p),
                "size": p.stat().st_size,
            }
    return [seen[k] for k in sorted(seen)]
